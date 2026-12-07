"""命令行搜索：综合 / 视频 / 用户 / 直播。

    # 综合（视频 + 偶尔的用户卡片），结果表导出到 data/exports/搜索_<关键词>/
    python tools/search_douyin.py "电商agent"

    # 只搜视频
    python tools/search_douyin.py "电商agent" --mode video --limit 200 --fmt excel

    # 搜博主（会从视频作者里反查同名号），只打印
    python tools/search_douyin.py "宁夏博物馆" --mode user

    # 搜正在直播的直播间
    python tools/search_douyin.py "电商" --mode live

四个页签背后其实只有两个接口能用（搜索页签参数被服务端忽略），
原因和证据见 ``services/search/models.py`` 顶部与 ``分析报告.md`` §6.9。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils.console import setup_console  # noqa: E402

setup_console()


def main() -> int:
    parser = argparse.ArgumentParser(description="抖音搜索（综合/视频/用户/直播）")
    parser.add_argument("keyword", help="搜索关键词")
    parser.add_argument("--mode", default="general",
                        choices=["general", "video", "user", "live"],
                        help="页签：general=综合 video=视频 user=用户 live=直播")
    parser.add_argument("--limit", type=int, default=100, help="最多要多少条结果（默认 100）")
    parser.add_argument("--fmt", default="csv", choices=["csv", "excel", "json"],
                        help="视频结果的导出格式")
    parser.add_argument("--headed", action="store_true", help="显示浏览器窗口")
    args = parser.parse_args()

    from core.api import DouyinApi
    from core.browser import launch
    from services.blogger.table_store import export as export_table, safe_name
    from services.search import SearchService
    from utils.paths import EXPORT_DIR

    session = None
    try:
        session = launch(headless=not args.headed)
        api = DouyinApi(session, on_event=print)
        api.open_home()
        bundle = SearchService(api).search(
            args.keyword, args.mode, limit=max(1, args.limit),
            on_event=lambda text: print(text),
        )

        print("-" * 62)
        print(f"搜索「{bundle.keyword}」（{bundle.mode}）：{bundle.summary()}")
        if bundle.error:
            print(f"⚠️ {bundle.error}")

        if bundle.videos:
            from datetime import datetime

            folder = EXPORT_DIR / f"搜索_{safe_name(bundle.keyword)}"
            suffix = {"csv": "csv", "excel": "xlsx", "json": "json"}[args.fmt]
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = export_table(
                bundle.videos, None, fmt=args.fmt, out_dir=folder,
                filename=f"搜索_{safe_name(bundle.keyword)}_{stamp}.{suffix}",
            )
            print(f"视频表：{path}")
        for user in bundle.users[:10]:
            print(f"用户：{user.nickname}  抖音号 {user.unique_id or '—'}  "
                  f"粉丝 {user.follower_count:,}  {user.home_url}")
        for live in bundle.lives[:10]:
            print(f"直播：{live.title[:20]}  主播 {live.nickname}  "
                  f"{live.user_count:,} 人在线  {live.url}")
        return 0 if bundle.total else 1
    finally:
        if session is not None:
            session.close()


if __name__ == "__main__":
    raise SystemExit(main())
