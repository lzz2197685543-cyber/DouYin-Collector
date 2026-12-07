"""GUI 集成冒烟测试：真的点一次「开始抓取」，走完整的线程 + 队列链路。

为什么不直接调 ``CrawlJob``：那样测不到最容易出错的地方 —— 后台线程往队列塞消息、
主线程消费、结果页刷新。这条链路断了，界面会"卡在抓取中"或者"抓完没数据"。

    python tools/gui_smoke.py            # 抓 2 页
    python tools/gui_smoke.py --limit 54

会把弹窗替换成记录，避免无人值守时卡在 messagebox 上。
"""

from __future__ import annotations

import argparse
import sys
import time
import tkinter.messagebox as mb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils.console import setup_console  # noqa: E402

setup_console()

DEMO_SEC_UID = "MS4wLjABAAAABe0Sk4t-7qp3gxByNKJfKdsoTNQQRC5NQ-17V5MU8bU"

#: 收集所有本来会弹出来的对话框，最后一起打印
DIALOGS: list[tuple[str, str]] = []


def _fake_box(kind):
    def handler(title="", message="", **_kw):
        DIALOGS.append((kind, f"{title}: {message}"))
        return True

    return handler


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=36)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--shot", default=str(ROOT / "docs" / "shot_blogger.png"))
    args = parser.parse_args()

    mb.showinfo = _fake_box("info")
    mb.showwarning = _fake_box("warning")
    mb.showerror = _fake_box("error")
    mb.askyesno = lambda *a, **k: True

    from gui.app import DouyinApp
    from services.blogger.job import CrawlOptions

    app = DouyinApp()
    app.update()

    if not app.login_state["valid"]:
        print(f"⛔ 登录态不可用：{app.login_state['reason']}")
        app.destroy()
        return 2

    crawl = app._pages["crawl"]
    # 走真实路径：侧栏切到博主作品 → 粘链接 → 开始抓取
    app.open_crawl("blogger")
    app.update()
    crawl.link_entry.set(DEMO_SEC_UID)
    crawl.parse_link()

    options = CrawlOptions(
        link=DEMO_SEC_UID,
        limit=args.limit,
        fmt="csv",
        headless=True,
        min_interval=float(app.settings.get("min_interval", 1.2)),
    )

    print(f"开始抓取（上限 {args.limit} 条）…")
    started = time.time()
    app.start_crawl(options)

    deadline = started + args.timeout
    while time.time() < deadline and app.last_outcome is None:
        app.update()
        time.sleep(0.05)

    app.update()
    outcome = app.last_outcome
    elapsed = round(time.time() - started, 1)

    print("-" * 60)
    if outcome is None:
        print(f"⛔ 超时（{args.timeout} 秒）仍未结束，running={app.running}")
        app.destroy()
        return 1

    print(f"结果：ok={outcome.ok} 条数={len(outcome.videos)} 页数={outcome.pages} 用时={elapsed}s")
    if outcome.error:
        print(f"错误：{outcome.error}")
    if outcome.export_path:
        exists = Path(outcome.export_path).exists()
        print(f"导出：{outcome.export_path} 存在={exists}")

    result = app.result_page
    rows = len(result.tree.get_children())
    print(f"结果页表格行数：{rows}")
    print(f"结果页标题：{result.name_label.cget('text')}")
    print(f"结果页副标题：{result.meta_label.cget('text')}")

    if app.running is not None:
        print(f"⚠️ 抓取结束后 running 仍为 {app.running}")
    if not crawl.start_button.winfo_exists():
        print("⚠️ 开始按钮不见了")

    from PIL import ImageGrab

    app._select("crawl")
    app.update()
    app.update()
    box = (app.winfo_rootx(), app.winfo_rooty(),
           app.winfo_rootx() + app.winfo_width(), app.winfo_rooty() + app.winfo_height())
    ImageGrab.grab(bbox=box).save(args.shot)
    print(f"截图：{args.shot}")

    if DIALOGS:
        print("弹出的对话框：")
        for kind, text in DIALOGS:
            print(f"  [{kind}] {text[:120]}")

    ok = (
        outcome.ok
        and outcome.videos
        and rows == len(outcome.videos)
        and outcome.export_path
        and Path(outcome.export_path).exists()
        and app.running is None
    )
    print("✅ 冒烟测试通过" if ok else "⛔ 冒烟测试失败")
    app.destroy()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
