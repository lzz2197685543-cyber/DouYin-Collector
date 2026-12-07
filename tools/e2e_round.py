"""验收这一轮改动：搜索筛选、单视频下载、评论总数、评论目录归位。

一次跑完三件事（每件都真联网，所以放后台跑）：

1. 搜索 + 筛选（"一周内"）→ 看命中条数、候选条数、返回的作品是否都在 7 天内；
2. 单视频下载 → 看 mp4 是否落盘、详情里的评论总数是否读到；
3. 评论（单条 20 条上限）→ 看 total 是否出现在结果里、导出目录是否 ``抖音评论/<ID>``。

    python tools/e2e_round.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils.console import setup_console  # noqa: E402

setup_console()

from core.api import DouyinApi  # noqa: E402
from core.browser import launch  # noqa: E402

AWEME_ID = "7666018772888619193"   # 宁夏博物馆，评论 7 条，110 秒


def check_search() -> None:
    from services.search import SearchFilters, SearchService

    print("\n========== 1. 搜索 + 本地筛选 ==========")
    session = launch(headless=True)
    try:
        api = DouyinApi(session)
        api.open_home()
        filters = SearchFilters(publish="week", sort="likes")
        bundle = SearchService(api).search("宁夏博物馆", "video", limit=30, filters=filters)
        print(f"候选 {bundle.candidates} 条 → 命中 {len(bundle.videos)} 条（筛选：{filters.describe()}）")
        now = time.time()
        for item in bundle.videos[:6]:
            age = (now - item.published_ts) / 86400
            print(f"   {item.aweme_id} 赞={item.digg_count:>5} {age:>5.1f}天前 {item.duration_s:>6.1f}s")
        ages = [(now - v.published_ts) / 86400 for v in bundle.videos]
        diggs = [v.digg_count for v in bundle.videos]
        print(f"全部在 7 天内 = {all(a <= 7.01 for a in ages)} | 点赞降序 = {diggs == sorted(diggs, reverse=True)}")
    finally:
        session.close()


def check_download() -> None:
    from services.download import DownloadOptions, VideoDownloadJob

    print("\n========== 2. 单视频下载 ==========")
    outcome = VideoDownloadJob(
        DownloadOptions(aweme_id=AWEME_ID),
        on_event=lambda t: print("   ", t),
    ).run()
    print(f"ok={outcome.ok} 文件={outcome.path} 大小={outcome.size/1024/1024:.1f}MB "
          f"评论总数={outcome.comment_count} 时长={outcome.duration_s}s")
    if outcome.path:
        print(f"文件存在 = {Path(outcome.path).exists()}")


def check_comments() -> None:
    from services.comment.job import CommentJob, CommentOptions

    print("\n========== 3. 评论（20 条上限）==========")
    outcome = CommentJob(
        CommentOptions(video_ids=[AWEME_ID], per_video_limit=20, fmt="csv"),
        on_event=lambda t: print("   ", t),
    ).run()
    print(f"ok={outcome.ok} 评论={len(outcome.comments)} 条 · 服务端总数={outcome.totals} "
          f"· 目录={outcome.export_root}")


if __name__ == "__main__":
    started = time.time()
    check_search()
    check_download()
    check_comments()
    print(f"\n总计 {time.time() - started:.0f} 秒")
