"""命令行抓取：不开 GUI 也能跑，方便定时任务和排障。

    python tools/crawl_blogger.py --link "https://www.douyin.com/user/MS4wLjAB..."
    python tools/crawl_blogger.py --link "https://v.douyin.com/xxxx/" --limit 20
    python tools/crawl_blogger.py --link MS4wLjABAAAA... --fmt excel
    python tools/crawl_blogger.py --link ... --headed     # 看着它跑，排障用
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from utils.console import setup_console  # noqa: E402

setup_console()

from services.blogger.job import CrawlJob, CrawlOptions  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="抓取一个博主的所有作品")
    parser.add_argument("--link", required=True, help="博主主页链接 / 短链 / sec_uid")
    parser.add_argument("--limit", type=int, default=None, help="只抓前 N 条")
    parser.add_argument("--fmt", default="csv", choices=["csv", "excel", "json"])
    parser.add_argument("--page-size", type=int, default=18)
    parser.add_argument("--max-pages", type=int, default=300)
    parser.add_argument("--headed", action="store_true", help="显示浏览器窗口")
    args = parser.parse_args()

    options = CrawlOptions(
        link=args.link,
        limit=args.limit,
        fmt=args.fmt,
        headless=not args.headed,
        page_size=args.page_size,
        max_pages=args.max_pages,
    )

    outcome = CrawlJob(options, on_event=print, on_page=lambda p, t: None).run()

    print("-" * 60)
    if outcome.profile and outcome.profile.nickname:
        print(f"博主：{outcome.profile.nickname}（{outcome.profile.unique_id or '无抖音号'}）")
        print(f"粉丝：{outcome.profile.follower_count}  "
              f"作品数（主页显示）：{outcome.profile.aweme_count}")
    print(f"抓取：{len(outcome.videos)} 条 / {outcome.pages} 页 / {outcome.elapsed_s} 秒")
    if outcome.export_path:
        print(f"文件：{outcome.export_path}")
    if outcome.api_summary:
        print(f"性能：{outcome.api_summary}")
    if outcome.error:
        print(f"⚠️ {outcome.error}")
    return 0 if outcome.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
