"""评论导出：CSV（两个文件）/ Excel（两个 sheet）/ JSON。

两个"为什么这样设计"：

1. **一个视频一个文件夹**（``data/exports/抖音评论/<作品ID>/``）。评论表和评论人表
   都是按视频抓的，混在一个目录里，几十个视频的文件名就只能靠时间戳猜了；
   分到作品 ID 命名的文件夹里，打开目录就知道这条视频的评论在哪，再配上
   ``视频信息.txt``（标题、博主、链接）就不用来回切换窗口对照。
2. **CSV 拆成两个文件**而不是塞一个，是因为评论表和评论人的列完全不同，
   塞一张表会出现大片空列，用户拿去透视时很难受。
"""

from __future__ import annotations

import csv
import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from services.blogger.table_store import safe_name
from services.comment.models import COMMENT_HEADERS, COMMENTER_HEADERS, CommentItem, Commenter
from utils.logger import get_logger
from utils.paths import EXPORT_DIR, ensure_dir

log = get_logger("douyin_export")

#: Excel/CSV 列宽
_WIDTHS = {
    "作品ID": 22, "评论ID": 22, "评论内容": 60, "点赞数": 9, "回复数": 9,
    "IP属地": 10, "发布时间": 20, "是否置顶": 9, "评论人昵称": 20,
    "评论人抖音号": 18, "评论人sec_uid": 46, "评论人uid": 20,
    "sec_uid": 46, "uid": 20, "评论条数": 10, "这些评论获赞": 13,
    "粉丝数": 10, "作品数": 10, "总获赞": 12, "认证": 18, "个人简介": 44,
    "抖音号": 18, "主页链接": 46,
}

#: 评论导出的根目录。所有视频的文件夹都放在这里面
COMMENT_ROOT_NAME = "评论"


def comments_root(root_dir: Optional[Path] = None) -> Path:
    """评论导出根目录，默认 ``data/exports/抖音评论``。"""
    return ensure_dir(root_dir or (EXPORT_DIR / COMMENT_ROOT_NAME))


def _comment_rows(comments: Sequence[CommentItem]) -> List[Dict[str, Any]]:
    return [item.to_row() for item in comments]


def _commenter_rows(commenters: Sequence[Commenter]) -> List[Dict[str, Any]]:
    return [item.to_row() for item in commenters]


# --------------------------------------------------------------------- 分组


def group_comments_by_video(comments: Sequence[CommentItem]) -> Dict[str, List[CommentItem]]:
    """按作品 ID 分组，保持抓取顺序（dict 有序，不用 OrderedDict）。"""
    groups: Dict[str, List[CommentItem]] = {}
    for item in comments:
        key = item.aweme_id or "未知作品"
        groups.setdefault(key, []).append(item)
    return groups


def commenters_for_video(
    comments: Sequence[CommentItem],
    pool: Dict[str, Commenter] = None,
) -> List[Commenter]:
    """从一条视频的评论里重新统计评论人。

    不能直接把全局评论人表按视频切 —— ``评论条数``/``这些评论获赞`` 是跨视频累加的，
    放进单视频文件夹就骗人了。所以这里按视频重算，只有粉丝数那几项从全局表里抄
    （那是用户属性，和哪条视频无关，也不必为一个视频重复请求资料接口）。

    ``pool`` 的键是 ``sec_uid``；没补资料的人不会出现在池子里，字段就是空。
    """
    pool = pool or {}
    people: Dict[str, Commenter] = {}
    for item in comments:
        if not item.user_sec_uid:
            continue
        person = people.get(item.user_sec_uid)
        if person is None:
            source = pool.get(item.user_sec_uid)
            person = replace(source) if source is not None else Commenter(
                sec_uid=item.user_sec_uid,
                nickname=item.user_nickname,
                unique_id=item.user_unique_id,
                uid=item.user_uid,
            )
            # 重算前先清零，避免把别的视频的计数带进来
            person.comment_count = 0
            person.digg_total = 0
            if not person.nickname:
                person.nickname = item.user_nickname
            if not person.unique_id:
                person.unique_id = item.user_unique_id
            person.ip_label = item.ip_label or person.ip_label
            people[item.user_sec_uid] = person
        person.comment_count += 1
        person.digg_total += item.digg_count
        person.ip_label = person.ip_label or item.ip_label
    # 评论多的排前面，方便看"谁在这个视频下最活跃"
    return sorted(people.values(), key=lambda p: (-p.comment_count, -p.digg_total))


# --------------------------------------------------------------------- 导出


def export_by_video(
    comments: Sequence[CommentItem],
    commenters: Sequence[Commenter] = (),
    *,
    fmt: str = "csv",
    root_dir: Optional[Path] = None,
    titles: Optional[Dict[str, str]] = None,
    blogger: str = "",
    stamp: Optional[str] = None,
) -> List[Path]:
    """按作品 ID 分文件夹导出，返回全部写出的文件。

    一条视频一个目录：``data/exports/抖音评论/<作品ID>/``，里面是

    - ``评论_<时间戳>.csv`` / ``评论人_<时间戳>.csv``
    - 或者一张 ``评论_<时间戳>.xlsx``（两个 sheet）
    - ``视频信息.txt``：标题、博主、链接、抓取时间，用来认人认视频

    文件名带时间戳是因为同一个视频可能反复抓（比如隔天再看新增的评论），
    写在同一个文件夹里也不会互相覆盖。
    """
    fmt = (fmt or "csv").lower()
    stamp = stamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    titles = titles or {}
    root = comments_root(root_dir)
    _write_root_readme(root)

    pool = {item.sec_uid: item for item in commenters if item.sec_uid}
    written: List[Path] = []

    for aweme_id, items in group_comments_by_video(comments).items():
        video_dir = ensure_dir(root / safe_name(aweme_id))
        people = commenters_for_video(items, pool) if commenters else []
        written.extend(_write_bundle(
            video_dir,
            comment_stem=f"评论_{stamp}",
            commenter_stem=f"评论人_{stamp}",
            comments=items,
            commenters=people,
            fmt=fmt,
        ))
        _write_info(
            video_dir,
            aweme_id=aweme_id,
            title=titles.get(aweme_id, ""),
            blogger=blogger,
            stamp=stamp,
            comment_count=len(items),
            people_count=len(people),
        )

    for path in written:
        log.info(f"已导出 → {path}")
    return written


def export_comments(
    comments: Sequence[CommentItem],
    commenters: Sequence[Commenter] = (),
    *,
    fmt: str = "csv",
    out_dir: Optional[Path] = None,
    stem: Optional[str] = None,
    subtitle: str = "",
) -> List[Path]:
    """老接口：所有评论写到一个目录（不再按视频分文件夹）。

    保留它是因为"其实我就想一次拿一张总表"也是合理需求（比如做词云），
    但 GUI/CLI 的默认路径已经改成 :func:`export_by_video`。
    """
    fmt = (fmt or "csv").lower()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    folder = safe_name(subtitle or COMMENT_ROOT_NAME)
    target_dir = ensure_dir(out_dir or (EXPORT_DIR / folder))
    # 文件名统一 "<前缀>_<时间戳>"，具体后缀由各格式自己加，
    # 避免出现 "抖音评论_评论_xxx_评论.csv" 这种重复字眼
    stem = stem or f"{folder}_{stamp}"
    return _write_bundle(
        target_dir,
        comment_stem=f"{stem}_评论",
        commenter_stem=f"{stem}_评论人",
        comments=comments,
        commenters=commenters,
        fmt=fmt,
    )


def _write_bundle(
    target_dir: Path,
    *,
    comment_stem: str,
    commenter_stem: str,
    comments: Sequence[CommentItem],
    commenters: Sequence[Commenter],
    fmt: str,
) -> List[Path]:
    """一个目录里写一套文件（csv 两个 / xlsx 一个 / json 一个）。"""
    written: List[Path] = []
    comment_rows = _comment_rows(comments)
    commenter_rows = _commenter_rows(commenters)

    if fmt in ("excel", "xlsx"):
        path = target_dir / f"{comment_stem}.xlsx"
        _write_excel(path, comment_rows, commenter_rows)
        written.append(path)
    elif fmt == "json":
        path = target_dir / f"{comment_stem}.json"
        payload = {
            "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "count": len(comments),
            "commenter_count": len(commenters),
            "comments": comment_rows,
            "commenters": commenter_rows,
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        written.append(path)
    elif fmt == "csv":
        path = target_dir / f"{comment_stem}.csv"
        _write_csv(path, comment_rows, COMMENT_HEADERS)
        written.append(path)
        if commenter_rows:
            path = target_dir / f"{commenter_stem}.csv"
            _write_csv(path, commenter_rows, COMMENTER_HEADERS)
            written.append(path)
    else:
        raise ValueError(f"不支持的导出格式：{fmt}")

    return written


def _write_root_readme(root: Path) -> None:
    """根目录放一份说明，免得过两天忘了子文件夹名是什么意思。已存在就不覆盖。"""
    path = root / "说明.txt"
    if path.exists():
        return
    path.write_text(
        "\n".join([
            "抖音评论导出说明",
            "",
            "每个子文件夹的名字 = 一条视频的作品 ID，里面只放这条视频的评论，",
            "所以看文件夹名就知道是哪条视频的评论区。",
            "",
            "文件夹里的文件：",
            "  评论_<时间戳>.csv     评论列表",
            "  评论人_<时间戳>.csv   评论人列表（评论条数按该视频单独统计）",
            "  评论_<时间戳>.xlsx    上面两张表做成两个 sheet（导出格式选 Excel 时）",
            "  视频信息.txt          标题、博主、视频链接、抓取时间",
            "",
            "同一个视频反复抓会生成多份带时间戳的文件，不会互相覆盖。",
        ]),
        encoding="utf-8",
    )


def _write_info(
    video_dir: Path,
    *,
    aweme_id: str,
    title: str,
    blogger: str,
    stamp: str,
    comment_count: int,
    people_count: int,
) -> None:
    """每个文件夹放一份``视频信息.txt``：光看 ID 认不出是哪个视频。"""
    taken = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]} {stamp[9:11]}:{stamp[11:13]}:{stamp[13:15]}"
    lines = [
        f"作品 ID：{aweme_id}",
        f"标题：{title or '（未知，单条视频模式下没取标题）'}",
        f"博主：{blogger or '（未知）'}",
        f"视频链接：https://www.douyin.com/video/{aweme_id}",
        f"抓取时间：{taken}",
        f"评论数：{comment_count}",
        f"评论人数：{people_count}",
        "",
        "说明：同一视频多次抓取会在本文件夹里生成多份带时间戳的文件，互不覆盖。",
    ]
    (video_dir / "视频信息.txt").write_text("\n".join(lines), encoding="utf-8")


# --------------------------------------------------------------------- 落盘


def _write_csv(path: Path, rows: List[Dict[str, Any]], headers: List[str]) -> None:
    # utf-8-sig：Excel 双击打开不乱码
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def _write_excel(path: Path, comment_rows: List[Dict[str, Any]],
                 commenter_rows: List[Dict[str, Any]]) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    sheets = [(book.active, "评论列表", COMMENT_HEADERS, comment_rows)]
    if commenter_rows:
        sheets.append((book.create_sheet("评论人"), "评论人", COMMENTER_HEADERS, commenter_rows))

    header_fill = PatternFill("solid", fgColor="1F2430")
    header_font = Font(color="FFFFFF", bold=True)

    for sheet, title, headers, rows in sheets:
        sheet.title = title
        sheet.append(headers)
        for row in rows:
            sheet.append([row.get(name, "") for name in headers])
        for cell in sheet[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
        for index, name in enumerate(headers, start=1):
            sheet.column_dimensions[get_column_letter(index)].width = _WIDTHS.get(name, 14)
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{sheet.max_row}"

    book.save(path)
