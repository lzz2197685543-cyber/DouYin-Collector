"""搜索模块的离线测试。

联网那部分靠 `probe_search_types.py` / 真跑验证，这里只用**假的 api** 钉住
"响应怎么被翻译成结果"——这部分错了不会报错，只会静默少数据。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.search.models import LiveHit, SearchBundle  # noqa: E402
from services.search.service import SearchService  # noqa: E402


def _aweme(aweme_id: str, desc: str = "标题", author: str = "某人") -> dict:
    return {
        "aweme_id": aweme_id,
        "desc": desc,
        "create_time": 1790000000,
        "video": {"duration": 15000, "width": 1080, "height": 1920,
                  "play_addr": {"url_list": ["https://v.example/1.mp4"]}},
        "statistics": {"digg_count": 10, "comment_count": 2},
        "author": {"nickname": author, "sec_uid": "SEC" + aweme_id},
        "music": {"title": "原声", "author": author,
                  "is_original_sound": True,
                  "play_url": {"url_list": ["https://a.example/1.m4a"]}},
    }


class FakeApi:
    """把预置的页摊平成作品列表，**按作品下标**响应 offset（和真实接口一致）。

    真实接口的 `offset` 是"已经拿了几条"，不是页码；而且一页经常只给 8~9 条，
    所以调用方必须按实际条数前进（这条语义有单独的测试钉住）。
    """

    def __init__(self, pages: list[dict]) -> None:
        self.pages = pages
        self.calls: list[dict] = []
        self.items: list[dict] = []
        self.user_blocks: list[dict] = []
        for page in pages:
            for block in page.get("data") or []:
                if block.get("aweme_info"):
                    self.items.append(block)
                elif block.get("user_list"):
                    self.user_blocks.append(block)

    def _slice(self, params: dict) -> dict:
        offset = int(params.get("offset", 0))
        count = int(params.get("count", 10))
        blocks = list(self.items[offset:offset + count])
        if offset == 0:
            blocks += self.user_blocks
        remaining = len(self.items) > offset + count
        return {"data": blocks, "has_more": 1 if remaining else 0}

    def get_json(self, path: str, params: dict, **_kwargs) -> dict:
        self.calls.append({"path": path, **params})
        return self._slice(params)

    def get_text(self, path: str, params: dict, **_kwargs) -> str:
        """首屏流式接口：chunked JSON（十六进制长度前缀 + JSON 体）。"""
        self.calls.append({"path": path, **params})
        payload = json.dumps(self._slice(params), ensure_ascii=False)
        return f"{len(payload):x}\n{payload}"


def test_general_search_collects_videos_and_users():
    pages = [
        {
            "data": [
                {"type": 1, "aweme_info": _aweme("700000000000000001", "第一条")},
                {"type": 4, "user_list": [{"user_info": {
                    "nickname": "宁夏博物馆", "sec_uid": "SEC_A", "short_id": "365814939",
                    "follower_count": 19156}}]},
            ],
            "has_more": 1,
        },
        {
            "data": [{"type": 1, "aweme_info": _aweme("700000000000000002", "第二条")}],
            "has_more": 0,
        },
    ]
    api = FakeApi(pages)
    bundle = SearchService(api, count=10).search("电商agent", "general", limit=10)

    assert [v.aweme_id for v in bundle.videos] == [
        "700000000000000001", "700000000000000002",
    ]
    assert [u.nickname for u in bundle.users] == ["宁夏博物馆"]
    assert bundle.pages == 1        # 首屏 stream 一次给完，has_more=0 就停
    assert bundle.error == ""
    # 视频是完整作品对象，音频/点赞这些字段应该跟着过来
    assert bundle.videos[0].digg_count == 10
    assert bundle.videos[0].music_url.startswith("https")


def test_video_mode_ignores_user_blocks():
    pages = [{
        "data": [
            {"type": 1, "aweme_info": _aweme("700000000000000001")},
            {"type": 4, "user_list": [{"user_info": {"nickname": "x", "sec_uid": "s"}}]},
        ],
        "has_more": 0,
    }]
    bundle = SearchService(FakeApi(pages)).search("关键词", "video")
    assert len(bundle.videos) == 1
    # 视频页签不该混进用户
    assert bundle.users == []


def test_search_dedupes_same_aweme_across_pages():
    page = {"data": [{"type": 1, "aweme_info": _aweme("700000000000000009")}],
            "has_more": 1}
    bundle = SearchService(FakeApi([page, page]), count=10).search("关键词", "video", limit=10)
    assert len(bundle.videos) == 1


class PageApi:
    """按顺序返回预置页（不管 offset），用来钉住翻页游标的推进方式。"""

    def __init__(self, pages: list[dict]) -> None:
        self.pages = pages
        self.calls: list[dict] = []

    def _next(self, path: str, params: dict) -> dict:
        self.calls.append({"path": path, **params})
        if not self.pages:
            return {"data": [], "has_more": 0}
        return self.pages.pop(0)

    def get_json(self, path: str, params: dict, **_kwargs) -> dict:
        return self._next(path, params)

    def get_text(self, path: str, params: dict, **_kwargs) -> str:
        payload = json.dumps(self._next(path, params), ensure_ascii=False)
        return f"{len(payload):x}\n{payload}"


def test_next_offset_advances_by_actual_items_not_count():
    """一页只给 2 条时必须按 2 前进：按 count(10) 推进会**凭空跳过** 8 条。"""
    pages = [
        {"data": [{"type": 1, "aweme_info": _aweme("1")},
                   {"type": 1, "aweme_info": _aweme("2")}], "has_more": 1},
        {"data": [{"type": 1, "aweme_info": _aweme("3")}], "has_more": 0},
    ]
    api = PageApi(pages)
    bundle = SearchService(api, count=10).search("关键词", "video", limit=10)

    assert [v.aweme_id for v in bundle.videos] == ["1", "2", "3"]
    offsets = [int(call["offset"]) for call in api.calls]
    assert offsets == [0, 2]           # 第二页从第 3 条（offset=2）接着拿


def test_empty_keyword_is_rejected_without_network():
    api = FakeApi([])
    bundle = SearchService(api).search("   ", "general")
    assert bundle.error
    assert api.calls == []


def test_live_hit_parses_rawdata():
    """直播间的标题/在线人数塞在 rawdata 这个 JSON 字符串里，别去顶层找。"""
    block = {
        "aweme_id": "7003",
        "author": {"nickname": "老陶聊电商", "short_id": "92921868113",
                   "sec_uid": "SEC_L", "room_id": "7003"},
        "rawdata": json.dumps({
            "id": 7003, "id_str": "7003", "title": "多多运营技巧分享中",
            "user_count": 528, "create_time": 1796201493,
            "stats": {"total_user": 3880},
            "cover": {"url_list": ["https://c.example/1.jpg"]},
        }),
    }
    hit = LiveHit.from_block(block)
    assert hit.room_id == "7003"
    assert hit.title == "多多运营技巧分享中"
    assert hit.user_count == 528
    assert hit.total_user == 3880
    assert hit.url == "https://live.douyin.com/7003"
    row = hit.to_row()
    assert row["主播"] == "老陶聊电商"
    assert row["在线人数"] == 528


def test_live_hit_survives_broken_rawdata():
    hit = LiveHit.from_block({"author": {"nickname": "x", "room_id": "1"},
                              "rawdata": "不是 JSON"})
    assert hit.room_id == "1"
    assert hit.title == ""
    assert hit.user_count == 0


def test_bundle_summary():
    bundle = SearchBundle(keyword="k", videos=[object()], lives=[object(), object()])
    assert "视频 1 条" in bundle.summary()
    assert "直播间 2 个" in bundle.summary()
    assert SearchBundle().summary() == "没有结果"

def test_parse_stream_handles_chunked_hex_prefixed_body():
    """首屏流式接口不是标准 JSON：块之间夹着十六进制长度前缀，还可能是多个块。"""
    from services.search.service import SearchService

    first = {"status_code": 0, "has_more": 1,
             "data": [{"type": 1, "aweme_info": _aweme("11")},
                        {"type": 1, "aweme_info": _aweme("12")}]}
    second = {"status_code": 0, "has_more": 0,
              "data": [{"type": 1, "aweme_info": _aweme("11")},   # 重复块要去掉
                         {"type": 1, "aweme_info": _aweme("13")}]}
    body = ""
    for chunk in (first, second):
        raw = json.dumps(chunk, ensure_ascii=False)
        body += f"{len(raw.encode('utf-8')):x}\n{raw}"
    blocks, has_more = SearchService._parse_stream(body)

    assert [b["aweme_info"]["aweme_id"] for b in blocks] == ["11", "12", "13"]
    assert has_more == 0


def test_parse_stream_falls_back_to_more_when_flag_missing():
    from services.search.service import SearchService

    body = json.dumps({"data": [{"type": 1, "aweme_info": _aweme("21")}]})
    blocks, has_more = SearchService._parse_stream(body)
    assert len(blocks) == 1
    assert has_more is True        # 不知道就当还有，宁可多翻一页
