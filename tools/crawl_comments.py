"""命令行抓评论。

三种输入都能用（同一套逻辑，GUI 里也是这三条路）：

    # 1. 单条视频
    python tools/crawl_comments.py --video "https://www.douyin.com/video/7707930813433768890"

    # 2. 一批作品：直接从本项目导出的 CSV 里读 aweme_id
    python tools/crawl_comments.py --file "data/exports/宁夏博物馆/宁夏博物馆_作品_xxx.csv"

    # 3. 一行一个链接的 txt
    python tools/crawl_comments.py --file videos.txt --per-video-limit 30

    # 顺带把评论人的粉丝数也补上（慢，每人一次请求）
    python tools/crawl_comments.py --video 7707930813433768890 --with-commenters

参数默认对风控友好：每条视频最多 50 条评论、请求间隔 1.2 秒。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils.console import setup_console  # noqa: E402

setup_console()

from core import urls  # noqa: E402
from services.comment.job import CommentJob, CommentOptions  # noqa: E402


def collect_ids(args) -> list[str]:
    ids: list[str] = []
    for raw in args.video or []:
        ids.append(urls.parse_video(raw))
    for file_path in args.file or []:
        ids.extend(urls.load_video_targets(file_path))
    if args.aweme_id:
        ids.extend(args.aweme_id)
    # 去重保序
    seen = set()
    unique = []
    for video_id in ids:
        if video_id not in seen:
            seen.add(video_id)
            unique.append(video_id)
    return unique


def main() -> int:
    parser = argparse.ArgumentParser(description="抖音评论抓取")
    parser.add_argument("--video", action="append", help="视频链接或 aweme_id，可重复")
    parser.add_argument("--aweme-id", nargs="*", help="直接给一批 aweme_id")
    parser.add_argument("--file", action="append", help="CSV/TXT 文件，里面是作品 ID 或链接")
    parser.add_argument("--per-video-limit", type=int, default=50,
                        help="每条视频抓多少条评论；0 = 全部（翻到没有了为止）")
    parser.add_argument("--all", action="store_true",
                        help="等价于 --per-video-limit 0：这条件视频的评论全都要")
    parser.add_argument("--with-commenters", action="store_true", help="补评论人资料（慢）")
    parser.add_argument("--max-commenters", type=int, default=300, help="补资料的人数上限")
    parser.add_argument("--fmt", default="csv", choices=["csv", "excel", "json"])
    parser.add_argument("--headed", action="store_true", help="显示浏览器窗口")
    parser.add_argument("--folder", default="", help="导出子目录名")
    args = parser.parse_args()

    if not (args.video or args.file or args.aweme_id):
        parser.error("至少要给一个 --video / --file / --aweme-id")

    try:
        video_ids = collect_ids(args)
    except urls.BadLinkError as exc:
        print(f"⛔ {exc}")
        return 2

    # 最多先跑 20 条，避免一条命令把一整个博主拖很久（真要全量就自己调大）
    if args.per_video_limit and len(video_ids) > 200:
        print(f"⚠️ 目标有 {len(video_ids)} 条，先只跑前 200 条")

    print(f"目标作品 {len(video_ids)} 条，每条"
          + ("**抓全部评论**（翻到没有为止）" if args.all or args.per_video_limit <= 0
             else f"最多 {args.per_video_limit} 条评论"))
    options = CommentOptions(
        video_ids=video_ids,
        per_video_limit=0 if args.all else args.per_video_limit,
        include_commenters=args.with_commenters,
        max_commenters=args.max_commenters,
        fmt=args.fmt,
        headless=not args.headed,
        folder=args.folder,
    )

    outcome = CommentJob(options, on_event=print).run()

    print("-" * 62)
    print(f"结果：ok={outcome.ok} 评论 {len(outcome.comments)} 条 "
          f"评论人 {len(outcome.commenters)} 个 用时 {outcome.elapsed_s}s")
    print(f"完成 {outcome.videos_done}/{outcome.videos_total} 条视频，翻了 {outcome.pages} 页")
    if outcome.api_summary:
        print(f"接口：{outcome.api_summary}")
    if outcome.failed:
        print("失败的作品：")
        for aweme_id, reason in outcome.failed:
            print(f"  {aweme_id}  {reason[:80]}")
    if outcome.export_root:
        print(f"导出目录：{outcome.export_root}（每个子文件夹 = 一条视频的作品 ID）")
    for path in outcome.export_paths[:8]:
        print(f"  文件：{path}")
    if len(outcome.export_paths) > 8:
        print(f"  …还有 {len(outcome.export_paths) - 8} 个文件")
    if outcome.error:
        print(f"错误：{outcome.error}")
    return 0 if outcome.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
