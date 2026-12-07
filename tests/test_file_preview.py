"""文件导入预览的读表 / 猜列 / 取 ID 测试（不开窗口）。"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.table_file import extract_ids, guess_link_column, read_table  # noqa: E402


def _write_csv(path: Path, rows: list[list[str]]) -> Path:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        csv.writer(handle).writerows(rows)
    return path


def test_reads_header_and_guesses_link_column(tmp_path):
    path = _write_csv(tmp_path / "list.csv", [
        ["序号", "标题", "视频链接", "点赞"],
        ["1", "第一条", "https://www.douyin.com/video/7300000000000000001", "10"],
        ["2", "第二条", "https://www.douyin.com/video/7300000000000000002", "20"],
    ])
    headers, rows = read_table(path)
    assert headers == ["序号", "标题", "视频链接", "点赞"]
    assert len(rows) == 2
    column = guess_link_column(headers, rows)
    assert headers[column] == "视频链接"
    assert extract_ids(rows, column, [0, 1]) == [
        "7300000000000000001", "7300000000000000002",
    ]


def test_plain_txt_without_header(tmp_path):
    path = tmp_path / "ids.txt"
    path.write_text(
        "https://www.douyin.com/video/7300000000000000011\n"
        "7300000000000000012\n",
        encoding="utf-8",
    )
    headers, rows = read_table(path)
    assert headers == ["行文本"]
    assert len(rows) == 2
    assert extract_ids(rows, 0, [1]) == ["7300000000000000012"]


def test_column_with_no_ids_is_handled(tmp_path):
    path = _write_csv(tmp_path / "mixed.csv", [
        ["标题", "备注"],
        ["随便一条", "无链接"],
        ["另一条", "https://www.douyin.com/video/7300000000000000021"],
    ])
    headers, rows = read_table(path)
    column = guess_link_column(headers, rows)
    assert headers[column] == "备注"
    assert extract_ids(rows, column, [0]) == []
    assert extract_ids(rows, column, [0, 1]) == ["7300000000000000021"]


def test_whole_row_mode_finds_share_text(tmp_path):
    path = tmp_path / "share.txt"
    path.write_text(
        "7.43 复制打开抖音，看看【某人】的作品 https://www.douyin.com/video/7300000000000000031\n",
        encoding="utf-8",
    )
    headers, rows = read_table(path)
    assert extract_ids(rows, 0, [0]) == ["7300000000000000031"]
    assert extract_ids(rows, -1, [0]) == ["7300000000000000031"]


def test_export_csv_from_this_project(tmp_path):
    export = ROOT / "data" / "exports" / "宁夏博物馆"
    candidates = sorted(export.glob("*.csv")) if export.exists() else []
    if not candidates:
        return
    headers, rows = read_table(candidates[0])
    column = guess_link_column(headers, rows)
    assert headers[column] in ("aweme_id", "作品ID", "视频链接")
    ids = extract_ids(rows, column, list(range(min(3, len(rows)))))
    assert ids and all(len(value) >= 15 for value in ids)
