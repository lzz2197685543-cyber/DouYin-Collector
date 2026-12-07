"""评论/评论人模型 + 导出的小测试。

这些转换是"接口响应 → 用户看到的表格"之间唯一的翻译层，字段错位最难发现
（导出的表看起来正常，只是某一列悄悄变成了空），所以逐字段钉住。
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.comment.models import (  # noqa: E402
    COMMENT_HEADERS,
    COMMENTER_HEADERS,
    CommentItem,
    Commenter,
)
from services.comment.table_store import export_by_video, export_comments  # noqa: E402

#: 真实响应里的一条评论（字段名照抄，别"优化"）
RAW_COMMENT = {
    "cid": "7500000000000000001",
    "text": "血火淬炼的中朝传统友谊",
    "create_time": 1780303796,
    "digg_count": 3683,
    "reply_comment_total": 12,
    "ip_label": "河南",
    "aweme_id": "7714305733994614025",
    "stick_position": 0,
    "user": {
        "uid": "83651833481",
        "sec_uid": "MS4wLjABAAAABe0Sk4t-7qp3gxByNKJfKdsoTNQQRC5NQ-17V5MU8bU",
        "unique_id": "",
        "short_id": "365814939",
        "nickname": "骏马科学健走天下为公",
        "signature": "健走教练",
        "region": "CN",
    },
}


def test_comment_item_fields():
    item = CommentItem.from_comment(RAW_COMMENT, "7714305733994614025")
    assert item.cid == "7500000000000000001"
    assert item.aweme_id == "7714305733994614025"
    assert item.digg_count == 3683
    assert item.reply_total == 12
    assert item.ip_label == "河南"
    assert item.is_top is False
    assert item.user_nickname == "骏马科学健走天下为公"
    # unique_id 是空的，要退到 short_id，否则导出的"评论人抖音号"整列空白
    assert item.user_unique_id == "365814939"
    assert item.published_at.startswith("2026-") or item.published_at.startswith("20")


def test_comment_item_to_row_matches_headers():
    row = CommentItem.from_comment(RAW_COMMENT).to_row()
    assert set(row) == set(COMMENT_HEADERS)


def test_commenter_from_user_and_merge():
    person = Commenter.from_user(RAW_COMMENT["user"])
    assert person.sec_uid.startswith("MS4wLjAB")
    assert person.unique_id == "365814939"
    # 还没补资料时，粉丝数这类字段导出成空串（而不是 0，避免用户以为是真 0）
    assert person.follower_count == 0
    assert person.to_row()["粉丝数"] == ""

    person.merge_profile({
        "follower_count": 274, "aweme_count": 249, "total_favorited": 10801,
        "signature": "健走教练", "custom_verify": "健身博主",
        "unique_id": "", "short_id": "365814939",
    })
    assert person.enriched is True
    assert person.follower_count == 274
    assert person.verify == "健身博主"
    row = person.to_row()
    assert row["粉丝数"] == 274
    assert row["主页链接"] == f"https://www.douyin.com/user/{person.sec_uid}"
    assert set(row) == set(COMMENTER_HEADERS)


def test_export_csv_two_files(tmp_path):
    comments = [CommentItem.from_comment(RAW_COMMENT)]
    person = Commenter.from_user(RAW_COMMENT["user"])
    person.comment_count = 1
    paths = export_comments(comments, [person], fmt="csv", out_dir=tmp_path,
                            stem="测试", subtitle="")
    assert len(paths) == 2
    comment_path = next(p for p in paths if "评论人" not in p.name)
    with comment_path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == COMMENT_HEADERS
    assert rows[1][2] == "血火淬炼的中朝传统友谊"


def test_export_excel_has_two_sheets(tmp_path):
    from openpyxl import load_workbook

    person = Commenter.from_user(RAW_COMMENT["user"])
    paths = export_comments([CommentItem.from_comment(RAW_COMMENT)], [person],
                            fmt="excel", out_dir=tmp_path, stem="测试", subtitle="")
    assert len(paths) == 1
    book = load_workbook(paths[0])
    assert book.sheetnames[:2] == ["评论列表", "评论人"]
    assert book["评论列表"].cell(row=1, column=3).value == "评论内容"


def test_export_excel_without_commenters_skips_sheet(tmp_path):
    """没抓评论人时不该留一张空表 —— 空表会让用户以为"抓到了但没数据"。"""
    from openpyxl import load_workbook

    paths = export_comments([CommentItem.from_comment(RAW_COMMENT)], [],
                            fmt="excel", out_dir=tmp_path, stem="测试", subtitle="")
    assert load_workbook(paths[0]).sheetnames == ["评论列表"]


# ---------------------------------------------------------------- 按视频分文件夹


def _fake_comment(cid: str, aweme_id: str, text: str = "路过") -> CommentItem:
    raw = dict(RAW_COMMENT)
    raw.update({"cid": cid, "aweme_id": aweme_id, "text": text})
    return CommentItem.from_comment(raw, aweme_id)


def test_export_by_video_one_folder_per_video(tmp_path):
    """一条视频一个文件夹，文件夹名就是作品 ID —— 这是"知道评论属于哪个视频"的关键。"""
    comments = [
        _fake_comment("1", "7000000000000000001", "第一条视频的评论"),
        _fake_comment("2", "7000000000000000001", "还是第一条"),
        _fake_comment("3", "7000000000000000002", "第二条视频的评论"),
    ]
    paths = export_by_video(
        comments, fmt="csv", root_dir=tmp_path,
        titles={"7000000000000000001": "视频甲的标题"},
        blogger="测试博主", stamp="20260101_120000",
    )
    assert {p.name for p in tmp_path.iterdir() if p.is_dir()} == {
        "7000000000000000001", "7000000000000000002",
    }

    first = tmp_path / "7000000000000000001"
    with (first / "评论_20260101_120000.csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    # 表头 + 2 条，绝不能混进第二条视频的评论
    assert len(rows) == 3
    assert [row[2] for row in rows[1:]] == ["第一条视频的评论", "还是第一条"]

    info = (first / "视频信息.txt").read_text(encoding="utf-8")
    assert "7000000000000000001" in info
    assert "视频甲的标题" in info
    assert "测试博主" in info
    assert "https://www.douyin.com/video/7000000000000000001" in info

    # 返回的文件都在各自文件夹里
    assert all(p.parent.name in {"7000000000000000001", "7000000000000000002"} for p in paths)


def test_commenters_are_recounted_per_video(tmp_path):
    """评论人表按视频重算：同一个人在两条视频下都留言，各自的「评论条数」要分开算。"""
    person = Commenter.from_user(RAW_COMMENT["user"])
    person.merge_profile({"follower_count": 274, "aweme_count": 249})
    comments = [
        _fake_comment("1", "7000000000000000001"),
        _fake_comment("2", "7000000000000000001"),
        _fake_comment("3", "7000000000000000002"),
    ]
    export_by_video(comments, [person], fmt="csv", root_dir=tmp_path, stamp="20260101_120000")

    def first_row(video_id: str) -> dict:
        path = tmp_path / video_id / "评论人_20260101_120000.csv"
        with path.open(encoding="utf-8-sig", newline="") as handle:
            return next(csv.DictReader(handle))

    assert first_row("7000000000000000001")["评论条数"] == "2"
    assert first_row("7000000000000000002")["评论条数"] == "1"
    # 粉丝数属于"人"的属性，不该被按视频重算清掉
    assert first_row("7000000000000000002")["粉丝数"] == "274"


def test_export_by_video_excel_keeps_two_sheets(tmp_path):
    from openpyxl import load_workbook

    person = Commenter.from_user(RAW_COMMENT["user"])
    paths = export_by_video([_fake_comment("1", "7000000000000000001")], [person],
                            fmt="excel", root_dir=tmp_path, stamp="20260101_120000")
    assert len(paths) == 1
    assert paths[0].parent.name == "7000000000000000001"
    assert load_workbook(paths[0]).sheetnames == ["评论列表", "评论人"]
