"""抖音号取值的兜底规则（unique_id 空时退 short_id）。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from utils.ids import pick_unique_id  # noqa: E402


def test_prefers_unique_id():
    assert pick_unique_id({"unique_id": "abc_123", "short_id": "999"}) == "abc_123"


def test_falls_back_to_short_id():
    """「宁夏博物馆」就是这种情况：unique_id 空，short_id 才是用户看到的号。"""
    assert pick_unique_id({"unique_id": "", "short_id": "365814939"}) == "365814939"


def test_zero_short_id_is_empty():
    assert pick_unique_id({"unique_id": "", "short_id": "0"}) == ""


def test_missing_fields():
    assert pick_unique_id({}) == ""
    assert pick_unique_id(None) == ""
