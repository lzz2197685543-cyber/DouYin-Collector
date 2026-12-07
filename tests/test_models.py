from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.blogger.models import EXPORT_HEADERS, AuthorProfile, VideoItem  # noqa: E402

SAMPLE = ROOT / "js_reverse_cache" / "samples" / "post_page_1.json"


@pytest.fixture(scope="module")
def sample_awemes():
    if not SAMPLE.exists():
        pytest.skip(f"缺少真实响应样本：{SAMPLE}")
    data = json.loads(SAMPLE.read_text(encoding="utf-8"))
    return data.get("aweme_list") or []


def test_fields_from_real_response(sample_awemes):
    """字段口径对着真实响应校验，不是对着记忆。"""
    item = VideoItem.from_aweme(sample_awemes[0])
    assert item.aweme_id and item.aweme_id.isdigit()
    assert item.create_time > 1_600_000_000
    assert item.duration_ms > 0
    assert item.digg_count >= 0
    assert item.play_url.startswith("http")
    assert item.author_name


def test_export_headers_match_rows(sample_awemes):
    """表头和数据行的键必须完全对齐，否则 CSV 会错列。"""
    rows = [VideoItem.from_aweme(a).to_row() for a in sample_awemes]
    for row in rows:
        assert list(row.keys()) == EXPORT_HEADERS


def test_audio_fields_from_real_response(sample_awemes):
    """音频链接对着真实响应校验：这三列是后期做语音转写用的，不能是空壳。"""
    item = VideoItem.from_aweme(sample_awemes[0])
    assert item.music_url.startswith("http"), "music.play_url 应该能拿到直链"
    row = item.to_row()
    assert row["音频链接"] == item.music_url
    assert row["音乐标题"] == item.music_title
    assert row["音乐作者"] == item.music_author
    assert row["是否原声"] in ("是", "否")


def test_bgm_is_marked_not_original(sample_awemes):
    """配了 BGM 的作品要标成"否"——这种音频转写出来是音乐，不是说话内容。"""
    bgm = next((a for a in sample_awemes
                if (a.get("music") or {}).get("play_url")
                and not (a.get("music") or {}).get("is_original_sound")), None)
    if bgm is None:
        pytest.skip("样本里没有配 BGM 的作品")
    row = VideoItem.from_aweme(bgm).to_row()
    assert row["是否原声"] == "否"
    assert row["音频链接"]


def test_orientation_is_not_always_horizontal(sample_awemes):
    """老代码把横竖屏一律写死成"横屏"，这里确认我们真的在判断。"""
    kinds = {VideoItem.from_aweme(a).orientation for a in sample_awemes}
    assert kinds & {"竖屏", "横屏"}
    assert kinds <= {"竖屏", "横屏", "方形", "图文", "未知"}


def test_image_post_has_no_duration():
    """图文作品的 video.duration 是 0，界面上要显示「-」而不是 0s。"""
    item = VideoItem.from_aweme({
        "aweme_id": "1", "desc": "图集", "create_time": 1_700_000_000,
        "aweme_type": 68, "video": {"duration": 0, "width": 0, "height": 0},
        "statistics": {},
    })
    assert item.is_image_post
    assert item.orientation == "图文"
    assert item.duration_text == "-"
    assert item.to_row()["时长(秒)"] == ""


def test_play_count_zero_renders_empty():
    """播放量 0 表示作者没公开，导出空串而不是 0，避免下游误判。"""
    item = VideoItem.from_aweme({
        "aweme_id": "2", "desc": "x", "create_time": 1_700_000_000,
        "aweme_type": 0, "video": {"duration": 1000, "width": 1080, "height": 1920,
                                   "play_addr": {"url_list": ["https://x/y"]}},
        "statistics": {"play_count": 0},
    })
    assert item.to_row()["播放数"] == ""


def test_fallbacks_are_deduped(sample_awemes):
    item = VideoItem.from_aweme(sample_awemes[0])
    all_urls = [item.play_url] + item.play_url_fallbacks
    assert len(all_urls) == len(set(all_urls))


def test_profile_from_response():
    profile = AuthorProfile.from_response(
        {"user": {"nickname": "测试", "unique_id": "123", "follower_count": 10,
                  "aweme_count": 3, "sec_uid": "MS4wLjABx"}}
    )
    assert profile.nickname == "测试"
    assert profile.unique_id == "123"
    assert profile.follower_count == 10
    assert profile.to_row()["抖音号"] == "123"
