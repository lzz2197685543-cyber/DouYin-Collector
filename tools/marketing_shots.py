"""生成小红书用的功能截图（演示数据，不碰真实账号/评论）。

只在本机跑，产物在 marketing/raw/。
"""

from __future__ import annotations

import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.blogger.job import CrawlOutcome  # noqa: E402
from services.blogger.models import AuthorProfile, VideoItem  # noqa: E402
from services.comment.job import CommentOutcome  # noqa: E402
from services.comment.models import CommentItem  # noqa: E402
from utils.console import setup_console  # noqa: E402

setup_console()
OUT = ROOT / "marketing" / "raw"
OUT.mkdir(parents=True, exist_ok=True)


def shot(app, name: str) -> None:
    from PIL import ImageGrab

    app.lift()
    app.attributes("-topmost", True)
    app.update_idletasks()
    app.update()
    time.sleep(0.5)
    x, y = app.winfo_rootx(), app.winfo_rooty()
    path = OUT / name
    ImageGrab.grab(bbox=(x, y, x + app.winfo_width(), y + app.winfo_height())).save(path)
    app.attributes("-topmost", False)
    print("截图：", path)


def videos(titles: list[str]) -> list[VideoItem]:
    now = int(time.time())
    rows = []
    for i, title in enumerate(titles, start=1):
        rows.append(VideoItem(
            aweme_id=f"73000000000000000{i}",
            desc=title,
            create_time=now - i * 86400,
            duration_ms=(18 + i * 23) * 1000,
            width=1080, height=1920,
            digg_count=1200 + i * 731,
            comment_count=83 + i * 17,
            collect_count=210 + i * 47,
            share_count=36 + i * 9,
            author_name="内容实验室",
            share_url=f"https://www.douyin.com/video/73000000000000000{i}",
            play_url="https://example.com/demo.mp4",
        ))
    return rows


def main() -> int:
    import tkinter.messagebox as mb

    mb.showinfo = lambda *a, **k: None
    mb.showwarning = lambda *a, **k: None
    mb.showerror = lambda *a, **k: None

    from gui import theme
    from gui.app import DouyinApp
    from utils import config_store

    snapshot = dict(config_store.load())
    app = DouyinApp()
    app.geometry("1320x860+40+30")
    app.update()
    if theme._THEME_MODE != "dark":
        app.toggle_theme()
        app.update()

    # 1) 博主作品：演示账号 + 演示作品
    profile = AuthorProfile(
        sec_uid="DEMO_SEC_UID_CONTENT_LAB",
        nickname="内容实验室",
        unique_id="demo_lab",
        signature="把内容运营拆成可复用的步骤",
        follower_count=128000,
        aweme_count=6,
        total_favorited=960000,
    )
    post = CrawlOutcome(
        ok=True, sec_uid=profile.sec_uid, profile=profile,
        videos=videos([
            "一条视频讲清：对标账号到底怎么拆",
            "剪辑新手最容易忽略的 3 个节奏问题",
            "用 AI 做选题，一周排满 7 条",
            "评论区才是最好的选题库",
            "口播不自然的 5 个原因",
            "从 0 到 1 做一个垂类账号",
        ]),
        pages=1, elapsed_s=8.2,
    )
    app.open_crawl("blogger")
    app.update()
    cp = app._pages["crawl"]
    cp.link_entry.set("demo_lab")
    cp.c_count.set("6 条")
    cp.c_page.set("1 页")
    cp.c_time.set("8 秒")
    app.result_page.switch_context("blogger")
    app.result_page.set_outcome(post)
    app.result_page.show_tab("post")
    app.update()
    shot(app, "blogger.png")

    # 2) 关键词搜索：演示结果
    search = CrawlOutcome(
        ok=True, keyword="电商agent",
        videos=videos([
            "电商 Agent 做详情页，一个季度省三万",
            "AI 剪辑工作流：从素材到成片",
            "一个人做矩阵号，怎么排期",
            "评论区里找选题的 4 个方法",
            "新手做口播，先练这 3 件事",
        ]),
        pages=3, elapsed_s=5.0,
    )
    app.open_crawl("search")
    app.update()
    cp = app._pages["crawl"]
    cp.link_entry.set("电商agent")
    cp.c_count.set("5 条")
    cp.c_page.set("1 页")
    cp.c_time.set("5 秒")
    app.result_page.switch_context("search")
    app.result_page.set_outcome(search)
    app.result_page.show_tab("post")
    app.update()
    shot(app, "search.png")

    # 3) 评论：演示评论 + 评论人
    now = int(time.time())
    comments = [
        CommentItem(
            aweme_id="7300000000000000001", cid=str(900000000000000000 + i),
            text=text, create_time=now - i * 3600, digg_count=40 + i * 21,
            reply_total=i % 4, ip_label=ip,
            user_nickname=name, user_unique_id=f"demo_{i}",
            user_sec_uid=f"DEMO_USER_{i}",
        )
        for i, (text, name, ip) in enumerate([
            ("这个拆法太实用了，正好在做对标", "运营小白", "上海"),
            ("请问评论人信息也能一起导出吗？", "剪辑阿柯", "浙江"),
            ("已收藏，今晚就照着试一遍", "做号日记", "广东"),
            ("选题库这个思路很好，学到了", "小北", "北京"),
            ("希望能出个批量导入的教程", "阿哲", "四川"),
            ("看完马上把自己的账号拆了一遍", "内容手记", "江苏"),
        ], start=1)
    ]
    outcome = CommentOutcome(
        ok=True, comments=comments, origin="video",
        videos_total=1, videos_done=1, pages=3, elapsed_s=4.2,
    )
    app.open_crawl("comment")
    app.update()
    cp = app._pages["crawl"]
    cp.link_entry.set("https://www.douyin.com/video/7300000000000000001")
    cp.c_count.set("6 条")
    cp.c_page.set("1 页")
    cp.c_time.set("4 秒")
    app.result_page.switch_context("comment")
    app.result_page.set_comments(outcome)
    app.result_page.show_tab("comment")
    app.update()
    shot(app, "comment.png")

    # 4) 视频下载：演示下载结果卡片
    from types import SimpleNamespace

    app.open_crawl("download")
    app.update()
    cp = app._pages["crawl"]
    cp.link_entry.set("https://www.douyin.com/video/7300000000000000001")
    cp.c_count.set("1 条")
    cp.c_page.set("1 / 1")
    cp.c_time.set("3 秒")
    cp.show_download(SimpleNamespace(
        path=Path("data/exports/视频下载/demo.mp4"),
        title="一条视频讲清：对标账号到底怎么拆",
        author="内容实验室",
        duration_s=41,
        size=18 * 1024 * 1024,
        comment_count=86,
    ))
    app.update()
    shot(app, "download.png")

    app.destroy()
    config_store.save(snapshot)
    print("完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
