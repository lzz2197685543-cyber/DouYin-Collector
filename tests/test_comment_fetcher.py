"""评论抓取的两条上限逻辑：普通上限 + 「抓全部」。

这里不联网，用假 api 造分页 —— 因为"翻页什么时候停"是最容易写错又最不容易发现的地方
（少翻一页只是数据少了几十条，界面上看不出来）。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.comment.fetcher import CommentFetcher  # noqa: E402


def _comment(cid: str, text: str = "评论") -> dict:
    return {
        "cid": cid,
        "text": text,
        "create_time": 1790000000,
        "digg_count": 1,
        "reply_comment_total": 0,
        "user": {"nickname": "某人", "sec_uid": "SEC" + cid, "uid": "1",
                 "short_id": "365814939"},
    }


class PagedApi:
    """按 cursor 返回预置页面。"""

    def __init__(self, pages: list[list[dict]], has_more_flags: list[bool] = None) -> None:
        self.pages = pages
        self.has_more_flags = has_more_flags or [True] * (len(pages) - 1) + [False]
        self.calls = 0

    def comments(self, aweme_id: str, cursor: str = "0", count: int = 20) -> dict:
        index = int(cursor or 0)
        self.calls += 1
        if index >= len(self.pages):
            return {"comments": [], "has_more": 0, "cursor": str(index)}
        return {
            "comments": self.pages[index],
            "has_more": 1 if self.has_more_flags[index] else 0,
            "cursor": str(index + 1),
        }


def _fetch(api: PagedApi, limit: int):
    fetcher = CommentFetcher(api, per_video_limit=limit, page_size=2)
    return fetcher.fetch(["7000000000000000001"])


def test_limit_stops_mid_video():
    pages = [[_comment("1"), _comment("2")], [_comment("3"), _comment("4")]]
    result = _fetch(PagedApi(pages), 3)
    assert len(result.comments) == 3
    assert [c.cid for c in result.comments] == ["1", "2", "3"]


def test_unlimited_fetches_every_page():
    """``per_video_limit=0`` 表示全都要：一直翻到 has_more=0。"""
    pages = [[_comment("1"), _comment("2")], [_comment("3"), _comment("4")],
             [_comment("5")]]
    api = PagedApi(pages)
    result = _fetch(api, 0)
    assert [c.cid for c in result.comments] == ["1", "2", "3", "4", "5"]
    assert api.calls == 3


def test_unlimited_ignores_limit_but_respects_has_more():
    """服务端说没有了就停，不要空转。"""
    pages = [[_comment("1")], []]
    api = PagedApi(pages, has_more_flags=[True, True])
    result = _fetch(api, 0)
    assert len(result.comments) == 1
    # 第二页返回空列表后必须停，而不是继续用同一个 cursor 打
    assert api.calls == 2
