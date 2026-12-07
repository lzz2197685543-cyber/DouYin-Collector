"""从用户粘进来的各种东西里，把 ``sec_user_id`` / ``aweme_id`` 抠出来。

用户在 GUI 里能粘的东西大概有六种，都得接住：

===========================  ============================================
``MS4wLjABAAAA...``           纯 sec_uid，直接用
``https://www.douyin.com/user/MS4wLjAB...``  主页链接
``https://v.douyin.com/iRxxxx/``             分享短链，要跳一次才知道
``https://www.douyin.com/video/7xxxx``       视频链接（抓评论用）
``7707930813433768890``                      纯数字 aweme_id
``宁夏博物馆`` / ``365814939``                昵称或抖音号，走搜索接口
===========================  ============================================

前五种在这里离线处理；第六种（昵称/抖音号）需要联网搜索，见
:mod:`services.blogger.search`。这里只负责判断"它看起来是不是一个抖音号"。
"""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Iterable, List, Optional

#: sec_uid 的固定开头，抖音所有用户的 sec_uid 都是这个前缀
SEC_UID_RE = re.compile(r"(MS4wLjAB[A-Za-z0-9_\-]{10,})")
#: 主页链接里的 sec_uid
USER_URL_RE = re.compile(r"douyin\.com/user/([^/?#\s]+)")
#: 短链域名
SHORT_HOSTS = ("v.douyin.com", "v.iesdouyin.com")

#: 视频链接里的 aweme_id（图文是 /note/，图集是 /slides/，都是同一个 ID 体系）
VIDEO_URL_RE = re.compile(r"douyin\.com/(?:video|note|slides)/(\d{15,25})")
#: 弹窗式视频链接（信息流里点开是 ``?modal_id=xxx``）
MODAL_ID_RE = re.compile(r"[?&]modal_id=(\d{15,25})")
#: 光秃秃的一串数字就是 aweme_id
BARE_ID_RE = re.compile(r"^\d{15,25}$")
#: 抖音号：字母数字下划线点，5~24 位，且不能全是数字（全数字的当 aweme_id 处理）
UNIQUE_ID_RE = re.compile(r"^[A-Za-z0-9_.]{5,24}$")


class BadLinkError(ValueError):
    """给的东西认不出来。消息直接展示给用户，所以要说人话。"""


def extract_sec_uid(text: str) -> Optional[str]:
    """能从文本里直接看出来的 sec_uid（不需要联网）。"""
    if not text:
        return None
    text = text.strip()

    match = SEC_UID_RE.search(text)
    if match:
        return match.group(1)

    match = USER_URL_RE.search(text)
    if match:
        candidate = match.group(1)
        # 链接里可能是抖音号而不是 sec_uid，这种情况下一步会走短链/报错分支
        if candidate.startswith("MS4wLjAB"):
            return candidate
        return None

    return None


def is_short_link(text: str) -> bool:
    return any(host in text for host in SHORT_HOSTS)


def resolve_short_link(url: str, *, timeout: int = 15) -> str:
    """跟随短链跳转，返回最终 URL。

    短链是 302，用 ``allow_redirects=True`` 一次拿到最终地址。这里不需要 Cookie，
    也不需要签名 —— 短链服务在普通 HTTP 层就跳了。
    """
    import requests

    headers = {
        "user-agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36"
        )
    }
    try:
        resp = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)
    except requests.RequestException as exc:
        raise BadLinkError(f"短链打不开：{exc}") from exc
    return resp.url


def parse(text: str, *, resolve: bool = True) -> str:
    """把用户输入变成 sec_uid。失败抛 :class:`BadLinkError`（消息可直接展示）。"""
    if not text or not text.strip():
        raise BadLinkError("请先粘贴博主的主页链接或 sec_uid")

    raw = text.strip()

    sec_uid = extract_sec_uid(raw)
    if sec_uid:
        return sec_uid

    if is_short_link(raw):
        if not resolve:
            raise BadLinkError("这是一个抖音短链，需要联网解析")
        final_url = resolve_short_link(raw)
        sec_uid = extract_sec_uid(final_url)
        if sec_uid:
            return sec_uid
        if "/video/" in final_url:
            raise BadLinkError(
                "这是视频链接而不是博主主页。请打开该视频的作者主页，"
                "复制形如 https://www.douyin.com/user/MS4wLjAB... 的链接。"
            )
        raise BadLinkError(f"短链跳转后仍没找到 sec_uid：{final_url}")

    if "/video/" in raw or "modal_id=" in raw:
        raise BadLinkError(
            "这是单条视频链接，不是博主主页。\n"
            "要抓这个博主的作品，请打开作者主页复制链接；\n"
            "只想抓这条视频的评论，请改用「视频」模式。"
        )

    if raw.lower().startswith(("http://", "https://")):
        raise BadLinkError(
            "链接里没有 sec_uid。主页链接应该是\n"
            "https://www.douyin.com/user/MS4wLjABAAAA...\n"
            "在浏览器地址栏复制完整的一串即可。"
        )

    # 剩下的可能是昵称/抖音号，交给搜索
    raise BadLinkError(f"「{raw[:24]}」看起来是昵称或抖音号，需要联网搜索才能定位")


def looks_like_keyword(text: str) -> bool:
    """判断输入是不是"需要用搜索才能定位"的昵称/抖音号。

    纯数字（19 位）是 aweme_id，不当关键词；sec_uid 和链接前面已经处理掉了。
    """
    raw = (text or "").strip()
    if not raw or len(raw) > 40:
        return False
    if BARE_ID_RE.match(raw) or SEC_UID_RE.search(raw):
        return False
    if raw.lower().startswith(("http://", "https://")):
        return False
    return bool(UNIQUE_ID_RE.match(raw)) or any("\u4e00" <= ch <= "\u9fff" for ch in raw)


# ------------------------------------------------------------------ 视频目标

def extract_video_id(text: str) -> Optional[str]:
    """从文本里抠出 aweme_id（不联网）。抠不到返回 None。"""
    if not text:
        return None
    for pattern in (VIDEO_URL_RE, MODAL_ID_RE):
        match = pattern.search(text)
        if match:
            return match.group(1)
    match = BARE_ID_RE.match(text.strip())
    return match.group(0) if match else None


def parse_video(text: str, *, resolve: bool = True) -> str:
    """把用户输入变成单个 aweme_id。"""
    raw = (text or "").strip()
    if not raw:
        raise BadLinkError("请先粘贴视频链接或作品 ID")

    video_id = extract_video_id(raw)
    if video_id:
        return video_id

    if is_short_link(raw):
        if not resolve:
            raise BadLinkError("这是抖音短链，需要联网解析")
        final_url = resolve_short_link(raw)
        video_id = extract_video_id(final_url)
        if video_id:
            return video_id
        if extract_sec_uid(final_url):
            raise BadLinkError("这是博主主页短链，不是单条视频。请改用「博主」模式。")
        raise BadLinkError(f"短链跳转后没找到视频 ID：{final_url}")

    if "/user/" in raw:
        raise BadLinkError(
            "这是博主主页链接，不是单条视频。\n"
            "只抓某条视频的评论，请在视频播放页复制链接（含 /video/ 或 modal_id=）。"
        )

    raise BadLinkError(
        f"认不出「{raw[:24]}」。需要视频链接（https://www.douyin.com/video/7...）"
        "或 19 位作品 ID。"
    )


#: 文本里独立的一串 15~25 位数字（前后不能挨着别的数字，否则是更长的串被截断）
BARE_ID_IN_TEXT_RE = re.compile(r"(?<!\d)(\d{15,25})(?!\d)")


def parse_video_list(text: str) -> List[str]:
    """多行文本 → 去重保序的 aweme_id 列表。

    一行里塞多个链接（抖音的分享文案就是这样）、一行里用逗号列好几个 ID，
    都要能接住，而且**保持出现顺序** —— 用户按顺序抓的期望很朴素。
    """
    found: List[str] = []
    seen = set()
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue

        # 把所有候选按"在行内的位置"排序，而不是先挑一个再放弃其他
        spans: List[tuple] = []
        for pattern in (VIDEO_URL_RE, MODAL_ID_RE):
            for match in pattern.finditer(line):
                spans.append((match.start(), match.group(1)))
        for match in BARE_ID_IN_TEXT_RE.finditer(line):
            spans.append((match.start(), match.group(1)))
        spans.sort()

        for _pos, video_id in spans:
            if video_id not in seen:
                seen.add(video_id)
                found.append(video_id)
    return found


def _read_text(path: Path) -> str:
    """按常见编码顺序试读，抖音导出的 CSV 是 utf-8-sig，老文件可能是 GBK。"""
    for encoding in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="utf-8", errors="ignore")


def _read_xlsx_rows(path: Path) -> Tuple[List[List[str]], int]:
    """读 .xlsx 的单元格，返回 (行, 被丢掉的数字 ID 个数)。

    **19 位作品 ID 只要被 Excel 存成数字，精度就没了**：float64 只能精确到 2^53
    （约 9e15），``7707930813433768892`` 读回来会变成 ``7707930813433768960``。
    用这种 ID 去抓，抓的是**另一条视频**——所以这里不硬转，直接把它们记下来，
    由调用方报错让用户把列改成文本，宁可报错也不能默默抓错。
    """
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - 环境里已经装了
        raise BadLinkError(f"读 Excel 需要 openpyxl：{exc}") from exc

    book = load_workbook(path, read_only=True, data_only=True)
    lossy = 0
    try:
        sheet = book.active
        rows: List[List[str]] = []
        for row in sheet.iter_rows(values_only=True):
            cells: List[str] = []
            for value in row:
                if value is None:
                    cells.append("")
                elif isinstance(value, (int, float)) and not isinstance(value, bool):
                    if float(value) >= 2 ** 53:
                        # 已经超过 float64 的精确范围，捞不回来了
                        lossy += 1
                        cells.append("")
                    else:
                        cells.append(str(int(value)) if float(value).is_integer() else str(value))
                else:
                    cells.append(str(value))
            rows.append(cells)
        return rows, lossy
    finally:
        book.close()


def load_video_targets(path: Path | str) -> List[str]:
    """从文件里批量读 aweme_id。

    支持这几种文件，用户不用关心自己手里的是哪种：

    1. **本项目导出的 CSV / Excel** —— 自动找 ``aweme_id`` 列（也认"作品id"之类的中文表头）；
    2. **一行一个链接/ID 的 txt**；
    3. **混着分享文案的文件** —— 从文本里正则捞。

    读不到任何 ID 时抛 :class:`BadLinkError`，消息里带上文件路径方便用户核对。
    """
    path = Path(path)
    if not path.exists():
        raise BadLinkError(f"文件不存在：{path}")
    if path.is_dir():
        raise BadLinkError(f"这是个文件夹，请选具体文件：{path}")

    suffix = path.suffix.lower()
    if suffix == ".xls":
        # 老版二进制格式，openpyxl 读不了，硬解也没必要
        raise BadLinkError(
            f"{path.name} 是老版 .xls，请用 Excel 打开后「另存为」.xlsx 再选。"
        )

    if suffix in (".xlsx", ".xlsm"):
        rows, lossy_ids = _read_xlsx_rows(path)
        if lossy_ids:
            raise BadLinkError(
                f"{path.name} 里有 {lossy_ids} 个作品 ID 被 Excel 存成了**数字**，"
                "19 位数超出精度范围，最后几位已经错了（拿去抓会抓到别的视频）。\n"
                "解决：在 Excel 里把 ID 那一列设成「文本」格式，重新保存后再选。"
            )
        # 单元格里可能整串都是分享文案，兜底时把整张表拼成文本再捞
        text = "\n".join(" ".join(cells) for cells in rows)
    else:
        text = _read_text(path)
        # 先按 CSV 试一次：本项目导出的作品表第一列就是 aweme_id
        try:
            rows = list(csv.reader(text.splitlines()))
        except csv.Error:
            rows = []

    header_ids: List[str] = []
    if rows:
        header = [cell.strip().lower() for cell in rows[0]]
        key_names = {"aweme_id", "awemeid", "作品id", "作品 id", "视频id", "视频 id"}
        for index, name in enumerate(header):
            if name in key_names:
                for row in rows[1:]:
                    if index < len(row) and BARE_ID_RE.match(row[index].strip()):
                        header_ids.append(row[index].strip())
                break

    result = header_ids or parse_video_list(text)
    # 去重保序
    seen = set()
    unique = []
    for video_id in result:
        if video_id not in seen:
            seen.add(video_id)
            unique.append(video_id)

    if not unique:
        raise BadLinkError(
            f"在 {path.name} 里没找到任何作品 ID。\n"
            "支持：本工具导出的 CSV / Excel、一行一个视频链接的 txt。"
        )
    return unique
