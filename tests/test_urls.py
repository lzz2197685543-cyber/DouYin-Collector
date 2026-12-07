from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import urls  # noqa: E402

SEC_UID = "MS4wLjABAAAABe0Sk4t-7qp3gxByNKJfKdsoTNQQRC5NQ-17V5MU8bU"


def test_pure_sec_uid():
    assert urls.extract_sec_uid(SEC_UID) == SEC_UID


def test_user_profile_url():
    url = f"https://www.douyin.com/user/{SEC_UID}?from_tab_name=main"
    assert urls.extract_sec_uid(url) == SEC_UID
    assert urls.parse(url) == SEC_UID


def test_url_with_extra_text():
    text = f"【某博主】 https://www.douyin.com/user/{SEC_UID} 复制此链接"
    assert urls.extract_sec_uid(text) == SEC_UID


def test_short_link_detected():
    assert urls.is_short_link("https://v.douyin.com/iRxAbCd/")
    assert not urls.is_short_link(f"https://www.douyin.com/user/{SEC_UID}")


def test_video_link_is_rejected_with_hint():
    """单条视频链接要给出"去主页复制"的提示，而不是抛个看不懂的错。"""
    with pytest.raises(urls.BadLinkError) as info:
        urls.parse("https://www.douyin.com/video/7707930813433768890")
    assert "博主主页" in str(info.value)


def test_nickname_is_rejected_with_search_hint():
    """昵称 / 抖音号不是链接，validate 阶段要提示"需要联网搜索"，而不是说认不出。"""
    with pytest.raises(urls.BadLinkError) as info:
        urls.parse("宁夏博物馆")
    assert "抖音号" in str(info.value)
    assert urls.looks_like_keyword("宁夏博物馆")
    assert urls.looks_like_keyword("365814939")


def test_empty_input():
    with pytest.raises(urls.BadLinkError):
        urls.parse("   ")


# ---------------------------------------------------------------- 视频 ID


def test_video_id_from_urls():
    expected = "7707930813433768890"
    assert urls.extract_video_id(f"https://www.douyin.com/video/{expected}") == expected
    assert urls.extract_video_id(f"https://www.douyin.com/note/{expected}") == expected
    assert urls.extract_video_id(
        f"https://www.douyin.com/discover?modal_id={expected}"
    ) == expected
    # 分享文案里粘出来的一整句话
    assert urls.extract_video_id(
        f"7.24 复制打开抖音，看看【某博主】 https://www.douyin.com/video/{expected}"
    ) == expected


def test_parse_video_rejects_user_url():
    with pytest.raises(urls.BadLinkError) as info:
        urls.parse_video(f"https://www.douyin.com/user/{SEC_UID}")
    assert "博主主页" in str(info.value)


def test_parse_video_list_dedupes_in_order():
    ids = urls.parse_video_list(
        "7707930813433768890\n7707930813433768891,7707930813433768890 "
        "https://www.douyin.com/video/7707930813433768892"
    )
    assert ids == ["7707930813433768890", "7707930813433768891",
                   "7707930813433768892"]


def test_load_video_targets_from_csv(tmp_path):
    """优先读 aweme_id 列：我们自己导出的作品表直接能当输入。"""
    csv_path = tmp_path / "作品.csv"
    csv_path.write_text(
        "aweme_id,标题\n7707930813433768890,一\n7707930813433768891,二\n",
        encoding="utf-8-sig",
    )
    assert urls.load_video_targets(csv_path) == [
        "7707930813433768890", "7707930813433768891"
    ]


def test_load_video_targets_from_text(tmp_path):
    txt = tmp_path / "链接.txt"
    txt.write_text(
        "https://www.douyin.com/video/7707930813433768890\n随便一句话\n",
        encoding="utf-8",
    )
    assert urls.load_video_targets(txt) == ["7707930813433768890"]


def test_load_video_targets_empty_file(tmp_path):
    empty = tmp_path / "空.txt"
    empty.write_text("没有任何作品 ID\n", encoding="utf-8")
    with pytest.raises(urls.BadLinkError) as info:
        urls.load_video_targets(empty)
    assert "作品 ID" in str(info.value)


def test_load_video_targets_from_xlsx(tmp_path):
    """Excel 也要能直接喂进来 —— 用户手里常常是 xlsx，不是 csv。"""
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.append(["aweme_id", "标题"])
    # 我们自己导出的表里 ID 是**文本**，写成字符串才不会丢精度
    sheet.append(["7707930813433768890", "一"])
    sheet.append(["7707930813433768892", "二"])
    path = tmp_path / "作品.xlsx"
    book.save(path)

    assert urls.load_video_targets(path) == [
        "7707930813433768890", "7707930813433768892"
    ]


def test_xlsx_numeric_ids_are_rejected_not_silently_wrong(tmp_path):
    """ID 存成数字时，Excel 已经把 19 位压成了 18 位 —— 必须报错，不能默默抓错视频。"""
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.append(["aweme_id"])
    sheet.append([7707930813433768892])   # 数值型
    path = tmp_path / "数字ID.xlsx"
    book.save(path)

    with pytest.raises(urls.BadLinkError) as info:
        urls.load_video_targets(path)
    assert "文本" in str(info.value)


def test_load_video_targets_from_xlsx_without_header(tmp_path):
    """没有 aweme_id 表头时，退化成"从单元格文本里正则捞链接"。"""
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.append(["备注"])
    sheet.append(["看这个 https://www.douyin.com/video/7707930813433768893 很好笑"])
    path = tmp_path / "无表头.xlsx"
    book.save(path)

    assert urls.load_video_targets(path) == ["7707930813433768893"]


def test_load_video_targets_rejects_old_xls(tmp_path):
    path = tmp_path / "老表格.xls"
    path.write_bytes(b"\xd0\xcf\x11\xe0")  # OLE 头，意思意思
    with pytest.raises(urls.BadLinkError) as info:
        urls.load_video_targets(path)
    assert "xlsx" in str(info.value)
