"""把 CSV / Excel / TXT 读成"表头 + 行"，供导入预览用。

和 :func:`load_video_targets` 的区别：那个直接给一批 ID，用户没得挑；
这个把原表端出来，让用户自己勾行、自己指哪一列是链接。
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import List, Tuple

from core.urls import BadLinkError, _read_text, _read_xlsx_rows, extract_video_id

#: 预览最多显示这么多行（大文件全塞进 Treeview 会卡）
MAX_PREVIEW_ROWS = 1000

_LINK_HEADERS = {
    "链接", "视频链接", "作品链接", "视频地址", "播放地址", "地址", "url", "link",
    "video_url", "play_url", "aweme_id", "awemeid", "作品id", "作品 id", "视频id",
    "视频 id", "id",
}


def _looks_like_data_cell(cell: str) -> bool:
    return bool(extract_video_id(cell.strip()))


def read_table(path: Path | str) -> Tuple[List[str], List[List[str]]]:
    """返回 (表头, 数据行)。没有表头时表头是 ``["行文本"]``。"""
    path = Path(path)
    if not path.exists():
        raise BadLinkError(f"文件不存在：{path}")
    if path.is_dir():
        raise BadLinkError(f"这是个文件夹，请选具体文件：{path}")

    suffix = path.suffix.lower()
    if suffix == ".xls":
        raise BadLinkError(
            f"{path.name} 是老版 .xls，请用 Excel 打开后「另存为」.xlsx 再选。"
        )

    if suffix in (".xlsx", ".xlsm"):
        rows, lossy = _read_xlsx_rows(path)
        if lossy:
            raise BadLinkError(
                f"{path.name} 里有 {lossy} 个作品 ID 被 Excel 存成了数字，"
                "最后几位已经错了（拿去抓会抓到别的视频）。\n"
                "解决：在 Excel 里把 ID 那一列设成「文本」，重新保存后再选。"
            )
    elif suffix == ".json":
        text = _read_text(path)
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise BadLinkError(f"{path.name} 不是合法 JSON：{exc}") from exc
        if isinstance(payload, dict):
            payload = next(
                (value for value in payload.values() if isinstance(value, list)),
                list(payload.values()),
            )
        rows = [[str(cell) for cell in row] if isinstance(row, (list, tuple))
                else [str(row)] for row in payload]
    else:
        text = _read_text(path)
        try:
            parsed = list(csv.reader(text.splitlines()))
        except csv.Error:
            parsed = []
        # 一行一个链接的 txt 被 csv 读成 ["https://..."]；单列文件也走这条
        rows = parsed or [[line] for line in text.splitlines()]

    rows = [row for row in rows if any(str(cell).strip() for cell in row)]
    if not rows:
        raise BadLinkError(f"{path.name} 是空的。")

    width = max(len(row) for row in rows)
    rows = [[str(cell).strip() for cell in row] + [""] * (width - len(row)) for row in rows]

    first = rows[0]
    has_header = not any(_looks_like_data_cell(cell) for cell in first) and any(
        first
    )
    if has_header:
        headers = [cell or f"列{i + 1}" for i, cell in enumerate(first)]
        body = rows[1:]
    else:
        headers = ["行文本"] if width == 1 else [f"列{i + 1}" for i in range(width)]
        body = rows
    if not body:
        raise BadLinkError(f"{path.name} 只有表头，没有数据行。")
    return headers, body


def guess_link_column(headers: List[str], rows: List[List[str]]) -> int:
    """猜哪一列是视频链接：先看表头名字，再看哪列能解析出 ID 最多。"""
    lowered = [header.strip().lower() for header in headers]
    for index, name in enumerate(lowered):
        if name in _LINK_HEADERS:
            return index
    scores = []
    for index in range(len(headers)):
        hits = sum(1 for row in rows[:200] if index < len(row)
                   and extract_video_id(row[index]))
        scores.append(hits)
    if scores and max(scores) > 0:
        return scores.index(max(scores))
    return 0


def extract_ids(rows: List[List[str]], column: int, selected: List[int]) -> List[str]:
    """按列取值并解析成 ID；解析不出来的行跳过。column=-1 表示整行拼起来找。"""
    found: List[str] = []
    seen = set()
    for row_index in selected:
        row = rows[row_index]
        cell = "\n".join(row) if column < 0 else (row[column] if column < len(row) else "")
        video_id = extract_video_id(cell)
        if video_id and video_id not in seen:
            seen.add(video_id)
            found.append(video_id)
    return found
