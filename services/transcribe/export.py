"""转写结果导出：一份 CSV（进表格）+ 每条一份 TXT（看原文/引用）。

落到哪个目录由调用方决定（``out_root``）：

* 从博主作品页转的 → ``data/exports/<博主>/转写``
* 从搜索结果转的   → ``data/exports/搜索_<词>/转写``
* 音频转写页独立转 → ``data/exports/音频转写``

CSV 汇总会**合并已有行**（按作品 ID 更新、新条目追加），
这样分几次转同一个博主不会把上一次的记录冲掉。原文整段进「原文」列。
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

from services.transcribe.models import Transcript
from services.transcribe.store import TranscriptStore
from utils.paths import EXPORT_DIR, ensure_dir, safe_filename

CSV_HEADER = [
    "作品ID", "标题", "作者", "时长(秒)", "字数", "语速(字/秒)",
    "模型", "一句话总结", "主题", "要点", "涉及数据", "提到的工具",
    "可执行建议", "提醒", "原文",
]

#: 独立「音频转写」功能的默认目录
STANDALONE_DIR_NAME = "音频转写"


def standalone_dir() -> Path:
    return ensure_dir(EXPORT_DIR / STANDALONE_DIR_NAME)


def _join(items) -> str:
    if isinstance(items, list):
        return " / ".join(str(item) for item in items)
    return str(items or "")


def _row(item: Transcript) -> List[str]:
    summary = item.summary or {}
    return [
        item.aweme_id, item.title, item.author,
        round(item.duration_s, 1), item.chars, f"{item.speech_rate:.2f}",
        item.model_name, summary.get("一句话总结", ""), summary.get("主题", ""),
        _join(summary.get("要点")), _join(summary.get("涉及数据")),
        _join(summary.get("提到的工具")), _join(summary.get("可执行建议")),
        "；".join(item.warnings), item.text,
    ]


def _read_existing(csv_path: Path) -> Tuple[List[str], List[List[str]]]:
    """读回已有汇总：返回 (表头, 行列表)。表头对不上就丢弃（老格式）。"""
    if not csv_path.exists():
        return [], []
    try:
        with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
    except (OSError, UnicodeError, csv.Error):
        return [], []
    if not rows:
        return [], []
    header = rows[0]
    if header != CSV_HEADER:
        return [], []
    return header, [row for row in rows[1:] if row]


def export_transcripts(
    aweme_ids: Iterable[str],
    *,
    store: TranscriptStore | None = None,
    out_root: Path | None = None,
) -> Tuple[Path, int]:
    """导出转写，返回 (目录, 条数)。没有缓存的 ID 会被跳过，不报错。"""
    store = store or TranscriptStore()
    items: List[Transcript] = []
    for aweme_id in aweme_ids:
        transcript = store.load(str(aweme_id))
        if transcript is not None:
            items.append(transcript)
    if not items:
        raise FileNotFoundError("这些作品还没有转写结果")

    root = ensure_dir(Path(out_root) if out_root else standalone_dir())
    csv_path = root / "转写汇总.csv"

    # 合并：已有行按作品 ID 建索引，本次的覆盖同 ID，新 ID 追加
    _, existing = _read_existing(csv_path)
    merged: Dict[str, List[str]] = {}
    order: List[str] = []
    for row in existing:
        key = row[0] if row else ""
        if key and key not in merged:
            merged[key] = row
            order.append(key)
    for item in items:
        key = item.aweme_id
        merged[key] = _row(item)
        if key not in order:
            order.append(key)

    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_HEADER)
        for key in order:
            row = merged[key]
            if len(row) < len(CSV_HEADER):
                row = row + [""] * (len(CSV_HEADER) - len(row))
            writer.writerow(row)

    for item in items:
        lines = [
            item.title or item.aweme_id,
            f"作者：{item.author}    时长：{item.duration_s:.0f} 秒    "
            f"字数：{item.chars}    模型：{item.model_name}",
            "=" * 60,
        ]
        summary = item.summary or {}
        if summary:
            lines.append(f"一句话总结：{summary.get('一句话总结', '')}")
            if summary.get("主题"):
                lines.append(f"主题：{summary['主题']}")
            for label in ("要点", "涉及数据", "提到的工具", "可执行建议", "金句"):
                values = summary.get(label) or []
                if values:
                    lines.append(f"\n【{label}】")
                    lines.extend(f"- {value}" for value in values)
            lines.append("\n" + "=" * 60)
        lines.append("【原文】")
        lines.append(item.text)
        if item.warnings:
            lines.append("\n提醒：" + "；".join(item.warnings))
        safe = safe_filename(
            item.title or item.aweme_id,
            fallback="transcript",
            # 给完整路径留余量：Windows 默认 260 字符，这里按 240 控
            limit=min(40, max(20, 240 - len(str(root)) - len(item.aweme_id) - len("_.txt") - 2)),
        )
        path = root / f"{item.aweme_id}_{safe}.txt"
        path.write_text("\n".join(lines), encoding="utf-8")

    return root, len(items)
