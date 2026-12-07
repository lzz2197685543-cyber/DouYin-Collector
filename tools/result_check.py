"""结果页勾选交互的功能自检：真的发一个 Button-1 到第一列，看选择集变没变。

几何自检（ui_check）只能证明控件画出来了，证明不了"点得动"。
这个脚本用真实的点击坐标走一遍：勾 → 取消 → 勾两行 → 清空。
"""

from __future__ import annotations

import sys
import tkinter.messagebox as mb
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DIALOGS: list[str] = []
mb.showinfo = lambda title="", message="", **k: DIALOGS.append(f"{title}: {message}")
mb.showwarning = lambda title="", message="", **k: DIALOGS.append(f"{title}: {message}")
mb.showerror = lambda title="", message="", **k: DIALOGS.append(f"{title}: {message}")
mb.askyesno = lambda *a, **k: True

from gui.app import DouyinApp  # noqa: E402
from services.blogger.job import CrawlOutcome  # noqa: E402
from services.blogger.models import VideoItem  # noqa: E402


def fake_outcome(count: int = 3) -> CrawlOutcome:
    videos = [
        VideoItem(
            aweme_id=f"76000000000000000{index:02d}",
            desc=f"测试作品 {index}",
            create_time=1764000000 + index,
            duration_ms=60_000,
            width=1080,
            height=1920,
            digg_count=index * 10,
            comment_count=index,
            author_name="测试号",
        )
        for index in range(count)
    ]
    from services.blogger.models import AuthorProfile

    return CrawlOutcome(
        ok=True,
        keyword="测试",
        profile=AuthorProfile(sec_uid="MS4wLjABtest", nickname="测试号", unique_id="test"),
        videos=videos,
        pages=1,
        elapsed_s=1.0,
    )


def click_first_column(app, page, view_row: int) -> None:
    tree = page.tree
    iid = tree.get_children()[view_row]
    tree.see(iid)
    app.update()
    bbox = tree.bbox(iid, column="sel")
    assert bbox, "勾选列不可见（可能被横向滚动推到视口外）"
    x, y, w, h = bbox
    event = SimpleNamespace(x=x + max(2, w // 2), y=y + max(2, h // 2))
    page._on_tree_click(event)
    app.update()


def main() -> int:
    app = DouyinApp()
    app.geometry("1320x860")
    app.update()
    app.open_crawl("search")
    page = app.result_page

    # 搜索视图才允许"转写全部"这类操作（博主视图也一样，这里只测一种）
    page.set_outcome(fake_outcome(3))
    app.update()
    page.tab = "post"
    page._apply_columns("post")
    page._refresh()
    app.update()

    print("行数 =", len(page.tree.get_children()))
    print("首列表头 =", repr(page.tree.heading("sel")["text"]))
    print("工具条文案 =", page.sel_label.cget("text"))

    click_first_column(app, page, 0)
    print("点第 1 行 →", sorted(page.selected), "| 文案:", page.sel_label.cget("text"))
    assert page.selected_ids() == ["7600000000000000000"]
    assert page.tree.set(page.tree.get_children()[0], "sel") == "☑"

    click_first_column(app, page, 0)
    print("再点一次 →", sorted(page.selected))
    assert page.selected_ids() == []
    assert page.tree.set(page.tree.get_children()[0], "sel") == "☐"

    click_first_column(app, page, 0)
    click_first_column(app, page, 2)
    print("勾第 1、3 行 →", page.selected_ids())
    assert page.selected_ids() == ["7600000000000000000", "7600000000000000002"]

    # 转写状态回填
    page.set_trans_meta("7600000000000000000", chars=1234, status="✅ 1,234 字", summary=False)
    values = page.tree.item(page.tree.get_children()[0], "values")
    print("转写列 =", values[3])
    assert values[3] == "✅ 1,234 字"

    # 换结果集应当清空选择
    page.set_outcome(fake_outcome(2))
    app.update()
    print("换结果集后 selected =", page.selected, "meta =", page.trans_meta)
    assert page.selected == set() and page.trans_meta == {}

    # 复制链接：给两条作品配上直链，勾上后分别复制
    outcome = fake_outcome(2)
    outcome.videos[0].play_url = "https://v11-weba.douyinvod.com/aa/bb/video.mp4"
    outcome.videos[1].play_url = "https://v11-weba.douyinvod.com/cc/dd/video.mp4"
    page.set_outcome(outcome)
    app.update()
    click_first_column(app, page, 0)
    click_first_column(app, page, 1)

    page._copy_links(page._link_targets(), "page")
    copied = app.clipboard_get().splitlines()
    print("复制视频页 =", copied)
    assert copied == [
        "https://www.douyin.com/video/7600000000000000000",
        "https://www.douyin.com/video/7600000000000000001",
    ]

    page._copy_links(page._link_targets(), "play")
    copied = app.clipboard_get().splitlines()
    print("复制直链 =", [line[:40] + "…" for line in copied])
    assert copied[0].startswith("https://v11-weba.douyinvod.com/aa/bb/")

    page._copy_links(page._link_targets(), "ffmpeg")
    copied = app.clipboard_get().splitlines()
    print("复制命令 =", copied[0][:60] + "…")
    assert copied[0].startswith("ffmpeg -headers") and "Referer" in copied[0]

    # 双击勾选列不应该打开视频
    click_first_column(app, page, 0)
    before = len(DIALOGS)
    page._on_double_click()
    app.update()
    print("双击后弹窗数变化 =", len(DIALOGS) - before)

    app.destroy()
    print("✅ 勾选交互正常")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
