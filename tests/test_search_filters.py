"""搜索筛选：参数翻译 + 事后复核。

筛选是**服务端**做的（``filter_selected`` JSON + ``is_filter_search=1``，
取证见 分析报告.md §6.11）。所以这里的测试重点变了：

* :meth:`SearchFilters.selected` / :meth:`api_params` 必须翻出页面真实的取值
  （``sort_type`` 1=最多点赞、2=最新，时长是 ``0-1`` 这种区间字符串）；
* :meth:`SearchFilters.match` 只做复核，**不能**再拿去删服务端返回的结果；
* 一条都没有时就是没有，不要退回"未筛选候选"（那是旧方案的行为）。

这些测试全是纯内存的，不联网。
"""

from __future__ import annotations

import json
import time

from services.blogger.models import VideoItem
from services.search.models import SearchBundle, SearchFilters


def make(aweme_id: str, *, digg: int = 0, duration_ms: int = 30_000,
         age_days: float = 0.0, image: bool = False) -> VideoItem:
    return VideoItem(
        aweme_id=aweme_id,
        desc="标题",
        create_time=int(time.time() - age_days * 86400),
        duration_ms=duration_ms,
        width=1080,
        height=1920,
        digg_count=digg,
        aweme_type=68 if image else 0,
        play_url="" if image else "https://v.example/x.mp4",
    )


def test_default_filters_are_inactive():
    filters = SearchFilters()
    assert not filters.active()
    assert filters.describe() == "不筛选"
    assert filters.selected() == {"sort_type": "0", "publish_time": "0"}


def test_likes_sort_orders_by_digg():
    items = [make("1", digg=10), make("2", digg=500), make("3", digg=99)]
    ordered = SearchFilters(sort="likes").sort_items(items)
    assert [item.aweme_id for item in ordered] == ["2", "3", "1"]


def test_latest_sort_orders_by_publish_time():
    items = [make("old", age_days=30), make("new", age_days=0), make("mid", age_days=5)]
    ordered = SearchFilters(sort="latest").sort_items(items)
    assert [item.aweme_id for item in ordered] == ["new", "mid", "old"]


def test_publish_window_match():
    filters = SearchFilters(publish="week")
    assert filters.match(make("fresh", age_days=1))
    assert not filters.match(make("stale", age_days=30))


def test_duration_buckets():
    short = make("short", duration_ms=30_000)
    mid = make("mid", duration_ms=120_000)
    long = make("long", duration_ms=400_000)

    assert SearchFilters(duration="short").match(short)
    assert not SearchFilters(duration="short").match(mid)
    assert SearchFilters(duration="mid").match(mid)
    assert SearchFilters(duration="long").match(long)
    assert not SearchFilters(duration="long").match(short)


def test_content_type_video_vs_image():
    video = make("v", duration_ms=10_000)
    image = make("i", duration_ms=0, image=True)

    assert SearchFilters(content="video").match(video)
    assert not SearchFilters(content="video").match(image)
    assert SearchFilters(content="image").match(image)
    assert not SearchFilters(content="image").match(video)


def test_describe_text():
    filters = SearchFilters(sort="likes", publish="day", duration="long", content="image")
    text = filters.describe()
    for piece in ("最多点赞", "一天内", "5 分钟以上", "只要图文"):
        assert piece in text


def test_api_params_use_page_proven_values():
    """取值必须和页面实测一致：sort 1=最多点赞、2=最新，时长是区间字符串。"""
    filters = SearchFilters(sort="likes", publish="day", duration="long", content="image")
    params = filters.api_params()

    assert json.loads(params["filter_selected"]) == {
        "sort_type": "1",
        "publish_time": "1",
        "filter_duration": "5-10000",
        "content_type": "2",
    }
    # 少了这个开关，服务端会无视 filter_selected（实测）
    assert params["is_filter_search"] == "1"
    assert params["search_channel"] == "aweme_general"
    assert params["list_type"] == "single"


def test_latest_and_likes_are_not_swapped():
    assert SearchFilters(sort="likes").selected()["sort_type"] == "1"
    assert SearchFilters(sort="latest").selected()["sort_type"] == "2"
    assert SearchFilters(sort="general").selected()["sort_type"] == "0"


def test_duration_values_are_ranges():
    assert SearchFilters(duration="short").selected()["filter_duration"] == "0-1"
    assert SearchFilters(duration="mid").selected()["filter_duration"] == "1-5"
    assert SearchFilters(duration="long").selected()["filter_duration"] == "5-10000"


def test_inactive_duration_and_content_are_omitted():
    """不选时长/内容时页面不带这两个键，我们也不带。"""
    selected = SearchFilters(publish="week").selected()
    assert "filter_duration" not in selected
    assert "content_type" not in selected


def test_image_post_is_never_matched_by_duration_rules():
    """图文作品的时长是 0，不能因为"小于 60 秒"就被当成短视频。"""
    image = make("img", duration_ms=0, image=True)
    assert not SearchFilters(duration="short").match(image)


def test_server_side_keeps_results_even_if_local_check_disagrees():
    """本地复核只提示，不删：服务端说符合就保留（边界差几个小时是常事）。"""
    from services.search.service import SearchService

    bundle = SearchBundle(keyword="测试", filters=SearchFilters(publish="day"))
    bundle.videos = [make("borderline", age_days=1.02)]
    logs: list[str] = []
    SearchService._apply_filters(bundle, limit=30, emit=logs.append)

    assert [v.aweme_id for v in bundle.videos] == ["borderline"]
    assert bundle.filter_empty is False
    # 措辞从"边界误差"改成了"不符合当前条件（多半是置顶/推荐位）"：
    # 筛选态走 single 之后，真漏进来的差的是几天，不是几小时。
    assert any("不符合当前条件" in line for line in logs)


def test_empty_result_is_empty_not_fallback():
    """服务端筛完没有就是没有：不退回未筛选结果（旧方案才那么干）。"""
    from services.search.service import SearchService

    bundle = SearchBundle(keyword="测试", filters=SearchFilters(publish="day"))
    logs: list[str] = []
    SearchService._apply_filters(bundle, limit=30, emit=logs.append)

    assert bundle.videos == []
    assert bundle.filter_empty is True
    assert any("一条都没有" in line for line in logs)
    assert "一条都没有" in bundle.summary()


def test_summary_mentions_server_side_count():
    bundle = SearchBundle(keyword="测试", filters=SearchFilters(publish="week"))
    bundle.videos = [make("a", age_days=1), make("b", age_days=2)]
    assert "服务端筛出 2 条" in bundle.summary()
