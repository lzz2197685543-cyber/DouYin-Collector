"""验收「搜索顺带下载 / 顺带评论」这条链的两个半成品函数（真联网，约 30 秒）。

只跑 GUI 里 ``_download_search_videos`` / ``_comments_after_search`` 这两个帮手，
不跑整条 `_keyword_worker`：那样会把 30 条视频全下下来（几百 MB），
我们只想验证"落哪个目录、事件带什么 origin"。

    python tools/e2e_search_followup.py
"""

from __future__ import annotations

import queue
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils.console import setup_console  # noqa: E402

setup_console()

from services.blogger.models import VideoItem  # noqa: E402

AWEME_ID = "7666018772888619193"
FOLDER = ROOT / "data" / "exports" / "搜索_e2e测试"


def main() -> int:
    import tkinter.messagebox as mb

    mb.showinfo = lambda *a, **k: None
    from gui.app import DouyinApp

    app = DouyinApp()
    app.update()
    events: queue.Queue = queue.Queue()
    app.events = events   # 换掉界面自己的队列，我们直接读

    video = VideoItem(
        aweme_id=AWEME_ID, desc="宁博文物直播间", create_time=int(time.time()),
        duration_ms=110_900, width=1080, height=1920, digg_count=100,
        play_url="https://example.invalid/x.mp4", author_name="宁夏博物馆",
    )

    print("\n========== 搜索 → 下载视频 ==========")
    done, failed, out_dir = app._download_search_videos([video], FOLDER)
    print(f"成功 {done} 个 / 失败 {failed} 个 → {out_dir}")
    files = list(Path(out_dir).glob("*.mp4")) if Path(out_dir).exists() else []
    print(f"目录里 mp4 数 = {len(files)}：{[f.name for f in files]}")

    print("\n========== 搜索 → 抓评论 ==========")
    app._comments_after_search([AWEME_ID], {AWEME_ID: "宁博文物直播间"},
                               FOLDER, "csv", False, 5)
    outcome = None
    while not events.empty():
        event = events.get()
        if event[0] == "comment_done":
            outcome = event[1]
    if outcome is None:
        print("⛔ 没收到 comment_done 事件")
        app.destroy()
        return 1
    print(f"origin={outcome.origin} 评论 {len(outcome.comments)} 条 "
          f"服务端总数={outcome.totals}")
    print(f"导出根目录={outcome.export_root}")
    expected = FOLDER / "评论"
    print(f"落在 搜索_<词>/评论 下 = {Path(outcome.export_root) == expected}")
    app.destroy()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
