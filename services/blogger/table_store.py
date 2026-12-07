"""导出：CSV / Excel / JSON。

几个刻意的选择：

* **CSV 用 ``utf-8-sig``**。不加 BOM 的话，Excel 双击打开中文就是乱码 —— 这是老代码
  里特意注释过的坑，继续沿用。
* **Excel 用 xlsxwriter 还是 openpyxl**：这里用 openpyxl，环境里已有，而且只需要
  塞数据 + 调列宽，不需要复杂图表。
* **文件名带时间戳**。同一个博主抓两次不该互相覆盖，出问题时能比对"上次和这次"。
"""

from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from services.blogger.models import EXPORT_HEADERS, AuthorProfile, VideoItem
from utils.logger import get_logger
from utils.paths import EXPORT_DIR, ensure_dir

log = get_logger("douyin_export")


def safe_name(text: str, fallback: str = "未命名", limit: int = 40) -> str:
    """把昵称变成合法目录/文件名。"""
    from utils.paths import safe_filename

    return safe_filename(text, fallback=fallback, limit=limit)


def _rows(videos: List[VideoItem], crawled_at: str) -> List[Dict[str, Any]]:
    return [item.to_row(crawled_at=crawled_at) for item in videos]


def export(
    videos: List[VideoItem],
    profile: Optional[AuthorProfile] = None,
    *,
    fmt: str = "csv",
    out_dir: Optional[Path] = None,
    filename: Optional[str] = None,
) -> Path:
    """导出作品列表，返回写出的文件路径。

    :param fmt: ``csv`` / ``excel`` / ``json``
    """
    fmt = (fmt or "csv").lower()
    crawled_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows = _rows(videos, crawled_at)

    nickname = safe_name((profile.nickname if profile else "") or "抖音博主")
    target_dir = ensure_dir(out_dir or (EXPORT_DIR / nickname))
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    if not filename:
        suffix = {"csv": "csv", "excel": "xlsx", "xlsx": "xlsx", "json": "json"}.get(fmt, "csv")
        filename = f"{nickname}_作品_{stamp}.{suffix}"
    path = target_dir / filename

    if fmt == "csv":
        _write_csv(path, rows)
    elif fmt in ("excel", "xlsx"):
        _write_excel(path, rows, profile)
    elif fmt == "json":
        _write_json(path, rows, profile, crawled_at)
    else:
        raise ValueError(f"不支持的导出格式：{fmt}")

    log.info(f"已导出 {len(rows)} 条 → {path}")
    return path


def _write_csv(path: Path, rows: List[Dict[str, Any]]) -> None:
    # utf-8-sig = 带 BOM 的 UTF-8，Excel 才认中文
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=EXPORT_HEADERS)
        writer.writeheader()
        writer.writerows(rows)


def _write_excel(path: Path, rows: List[Dict[str, Any]], profile: Optional[AuthorProfile]) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    sheet = book.active
    sheet.title = "作品列表"

    sheet.append(EXPORT_HEADERS)
    for row in rows:
        sheet.append([row.get(name, "") for name in EXPORT_HEADERS])

    header_fill = PatternFill("solid", fgColor="1F2430")
    header_font = Font(color="FFFFFF", bold=True)
    for cell in sheet[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    # 列宽：标题和直链给宽一点，数字列窄一点
    widths = {
        "aweme_id": 22, "作者": 18, "标题": 46, "发布时间": 20, "时长(秒)": 10,
        "横竖屏": 9, "点赞数": 10, "评论数": 10, "收藏数": 10, "转发数": 10,
        "播放数": 10, "是否置顶": 9, "视频链接": 46, "视频直链": 40,
        "封面直链": 40, "音频链接": 46, "音乐标题": 26, "音乐作者": 18,
        "是否原声": 10, "抓取时间": 20,
    }
    for index, name in enumerate(EXPORT_HEADERS, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = widths.get(name, 14)

    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(EXPORT_HEADERS))}{sheet.max_row}"

    if profile is not None and profile.nickname:
        info = book.create_sheet("博主信息")
        for key, value in profile.to_row().items():
            info.append([key, value])
        info.column_dimensions["A"].width = 12
        info.column_dimensions["B"].width = 60

    book.save(path)


def _write_json(
    path: Path, rows: List[Dict[str, Any]], profile: Optional[AuthorProfile], crawled_at: str
) -> None:
    payload = {
        "exported_at": crawled_at,
        "profile": profile.to_row() if profile else {},
        "count": len(rows),
        "videos": rows,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
