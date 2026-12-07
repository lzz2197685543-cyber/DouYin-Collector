"""开发期几何探针：同一进程里建窗口 → 量尺寸 → 截图 → 退出。

比"起进程 + 抓全屏"可靠得多：坐标不会因为窗口被别的程序挡住而跑偏，
量出来的数字和截出来的画面对得上，改布局时能快速迭代。

    python tools/dev_probe.py docs/_probe.png --page crawl
    python tools/dev_probe.py docs/shot_blogger.png --page result
    python tools/dev_probe.py docs/shot_settings.png --page settings

``--page result`` 会用 ``js_reverse_cache/samples/post_page_1.json`` 里的真实响应
造一批数据，不需要联网就能看到表格最终长什么样。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils.console import setup_console  # noqa: E402

setup_console()

from gui.app import DouyinApp  # noqa: E402


def dump(widget, name: str) -> None:
    try:
        print(f"  {name:26s} {widget.winfo_class():12s} "
              f"pos=({widget.winfo_rootx()},{widget.winfo_rooty()}) "
              f"size={widget.winfo_width():4d}x{widget.winfo_height():4d} "
              f"req={widget.winfo_reqwidth():4d}x{widget.winfo_reqheight():4d}")
    except Exception as exc:  # noqa: BLE001
        print(f"  {name:26s} <{exc}>")


def load_demo_outcome():
    """用真实样本造一个结果，供结果页预览。"""
    from services.blogger.job import CrawlOutcome
    from services.blogger.models import AuthorProfile, VideoItem

    sample = ROOT / "js_reverse_cache" / "samples" / "post_page_1.json"
    data = json.loads(sample.read_text(encoding="utf-8"))
    videos = [VideoItem.from_aweme(a) for a in data.get("aweme_list") or []]
    profile = AuthorProfile(
        sec_uid="MS4wLjABAAAABe0Sk4t-7qp3gxByNKJfKdsoTNQQRC5NQ-17V5MU8bU",
        nickname="宁夏博物馆", unique_id="365814939",
        follower_count=19160, aweme_count=382,
    )
    return CrawlOutcome(
        ok=True, profile=profile, videos=videos, pages=22, elapsed_s=38.9,
        export_path=ROOT / "data" / "exports" / "宁夏博物馆" / "宁夏博物馆_作品_20261201_181758.csv",
    )


def load_demo_comment_outcome():
    """用真实抓到的评论数据造一个结果，供评论页签预览（离线可复现）。"""
    from services.comment.job import CommentOutcome
    from services.comment.models import CommentItem, Commenter

    raw = json.loads((ROOT / "js_reverse_cache" / "samples" / "comment_page_big.json")
                     .read_text(encoding="utf-8"))
    comments = [CommentItem.from_comment(item, raw.get("aweme_id", ""))
                for item in raw.get("comments") or []]

    demo_path = ROOT / "js_reverse_cache" / "samples" / "comment_demo.json"
    commenters = []
    if demo_path.exists():
        payload = json.loads(demo_path.read_text(encoding="utf-8"))
        for row in payload.get("commenters") or []:
            commenters.append(Commenter(
                sec_uid=row.get("sec_uid", ""),
                nickname=row.get("评论人昵称", ""),
                unique_id=row.get("抖音号", ""),
                uid=str(row.get("uid", "")),
                signature=row.get("个人简介", ""),
                ip_label=row.get("IP属地", ""),
                verify=row.get("认证", ""),
                comment_count=int(row.get("评论条数") or 0),
                digg_total=int(row.get("这些评论获赞") or 0),
                follower_count=int(row.get("粉丝数") or 0),
                aweme_count=int(row.get("作品数") or 0),
                total_favorited=int(row.get("总获赞") or 0),
                enriched=bool(row.get("粉丝数")),
            ))
    else:
        for item in comments:
            commenters.append(Commenter(
                sec_uid=item.user_sec_uid, nickname=item.user_nickname,
                unique_id=item.user_unique_id, uid=item.user_uid,
                ip_label=item.ip_label, comment_count=1, digg_total=item.digg_count,
            ))

    return CommentOutcome(
        ok=True, comments=comments, commenters=commenters,
        videos_total=1, videos_done=1, pages=2, elapsed_s=71.3,
        export_paths=[ROOT / "data" / "exports" / "人民日报" / "人民日报_20261202_102810.json"],
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("out", nargs="?", default=str(ROOT / "docs" / "_probe.png"))
    parser.add_argument("--page", default="crawl", choices=["crawl", "settings"])
    parser.add_argument("--tab", default="", choices=["", "post", "comment", "commenter"])
    parser.add_argument("--comments", action="store_true", help="采集页勾上评论")
    parser.add_argument("--mode", default="",
                        choices=["", "blogger", "search", "comment", "download"],
                        help="切到哪个功能（截图用）")
    parser.add_argument("--fill", default="", help="采集页输入框里填的内容")
    parser.add_argument("--download-input", default="", choices=["", "link", "file"],
                        help="下载模式的输入方式（截图用）")
    parser.add_argument("--download-done", action="store_true",
                        help="下载模式：填一张「下载完成」的结果卡（截图用）")
    parser.add_argument("--comment-input", default="", choices=["", "link", "file"],
                        help="评论模式的输入方式")
    parser.add_argument("--search-tab", default="", choices=["", "general", "video"],
                        help="搜索页签")
    parser.add_argument("--filters", action="store_true", help="搜索页展开筛选面板")
    parser.add_argument("--search", default="", help="按搜索结果的形态造数据（只给关键词）")
    parser.add_argument("--theme", default="", choices=["", "dark", "light"],
                        help="截图前强制切到哪套配色")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()
    out = Path(args.out)

    app = DouyinApp()
    app.update_idletasks()
    app.update()

    if args.theme:
        from gui import theme

        if theme._THEME_MODE != args.theme:
            app.toggle_theme()
            app.update()

    crawl = app._pages["crawl"]
    if args.mode:
        app.open_crawl(args.mode)
    if args.search_tab:
        crawl.search_tabs.set(args.search_tab)
        crawl._on_search_tab_change(args.search_tab)
    if args.filters:
        crawl._filter_values = {"sort": "likes", "publish": "week",
                                "duration": "all", "content": "all"}
        crawl._on_filter_change()
    if args.comment_input:
        crawl.comment_inputs.set(args.comment_input)
        crawl._on_comment_input_change(args.comment_input)
    if args.download_input:
        crawl.download_inputs.set(args.download_input)
        crawl._on_download_input_change(args.download_input)
    if args.download_done:
        from pathlib import Path as _P

        from services.download.service import DownloadOutcome

        crawl.show_download(DownloadOutcome(
            ok=True, aweme_id="7699335367383616777",
            title="我用豆包Agent做详情页，一个季度省三万",
            author="陈予桉",
            path=_P("data/exports/视频下载/001_7699335367383616777_我用豆包Agent做详情页.mp4"),
            size=17_400_000, duration_s=243.0, comment_count=1286, digg_count=8655,
            elapsed_s=6.2, api_summary="3 次请求 / 1.4 秒",
        ))
        crawl.action_hint.configure(text="下载完成")
    if args.fill:
        crawl.link_entry.set(args.fill)
    if args.comments:
        crawl.var_comments.set(True)
        crawl._on_comments_toggle()

    if args.search:
        # 搜索结果页：没有博主资料，只有关键词
        outcome = load_demo_outcome()
        outcome.keyword = args.search
        outcome.profile = None
        outcome.pages = 4
        outcome.elapsed_s = 13.8
        outcome.export_path = (ROOT / "data" / "exports" / f"搜索_{args.search}"
                               / f"搜索_{args.search}_20261202_174909.csv")
        app.result_page.set_outcome(outcome)
    elif args.tab:
        # 博主结果 + 演示评论，给「评论 / 评论人」页签截图用
        app.result_page.set_outcome(load_demo_outcome())
        app.result_page.set_comments(load_demo_comment_outcome())
    if args.tab:
        app.result_page.show_tab(args.tab)

    app._select("settings" if args.page == "settings" else "crawl")
    app.lift()
    app.attributes("-topmost", True)
    app.update_idletasks()
    app.update()
    app.update()

    if not args.quiet:
        crawl = app._pages["crawl"]
        print("窗口与根容器：")
        dump(app, "root")
        dump(crawl, "crawl_page")
        for row, name in ((0, "banner"), (1, "card_author"), (2, "card_content"),
                          (3, "action"), (4, "log_card")):
            grid = crawl.grid_slaves(row=row)
            if grid:
                dump(grid[0], name)
        print("卡片内部：")
        dump(crawl.link_entry, "link_entry")
        dump(crawl.log_view, "log_view")
        if args.page == "result":
            page = app.result_page
            dump(page.tree, "tree")
            print(f"  表格行数：{len(page.tree.get_children())}")

    from PIL import ImageGrab

    box = (app.winfo_rootx(), app.winfo_rooty(),
           app.winfo_rootx() + app.winfo_width(), app.winfo_rooty() + app.winfo_height())
    image = ImageGrab.grab(bbox=box)
    out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out)
    print(f"\n截图：{out} ({image.size[0]}x{image.size[1]})")

    app.destroy()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
