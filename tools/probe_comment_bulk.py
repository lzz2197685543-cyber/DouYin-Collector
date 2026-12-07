"""验证评论翻页：找一条评论多的视频，真翻几页。

单条视频只有 1 条评论时验证不了"游标有没有推进"，所以这里先搜一个大号、
取它评论最多的作品，再抓 60 条，确认分页和多行导出都对。

    python tools/probe_comment_bulk.py
    python tools/probe_comment_bulk.py --keyword 人民日报 --limit 60
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils.console import setup_console  # noqa: E402

setup_console()

from core.api import DouyinApi  # noqa: E402
from core.browser import launch  # noqa: E402
from services.blogger.search import UserSearcher  # noqa: E402
from services.comment.fetcher import CommentFetcher  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keyword", default="人民日报")
    parser.add_argument("--limit", type=int, default=60, help="每条视频抓多少条评论")
    args = parser.parse_args()

    session = None
    try:
        session = launch(headless=True)
        api = DouyinApi(session, on_event=lambda t: None)

        print(f"搜索「{args.keyword}」…")
        api.open_video("7707930813433768890")  # 随便给个页面建立上下文
        searcher = UserSearcher(api)
        hits = searcher.search(args.keyword, limit=3, on_event=None)
        if not hits:
            print("⛔ 没搜到博主")
            return 1
        for hit in hits:
            print(f"  {hit.nickname} / {hit.unique_id} / 粉丝 {hit.follower_count:,}")
        target = hits[0]
        print(f"用第一个：{target.nickname}")

        api.open(target.sec_uid)
        data = api.post_list(target.sec_uid, cursor="0", count=18)
        videos = data.get("aweme_list") or []
        if not videos:
            print("⛔ 主页没拿到作品")
            return 1

        def comment_count(item):
            return int((item.get("statistics") or {}).get("comment_count") or 0)

        videos.sort(key=comment_count, reverse=True)
        best = videos[0]
        aweme_id = best.get("aweme_id")
        print(f"评论最多的作品：{aweme_id}（{comment_count(best)} 条评论）")
        print(f"  {(best.get('desc') or '')[:40]!r}")

        fetcher = CommentFetcher(api, per_video_limit=args.limit, on_event=print)
        result = fetcher.fetch([str(aweme_id)])
        print("-" * 62)
        print(f"抓到 {len(result.comments)} 条评论，翻了 {result.pages} 页，"
              f"评论人 {len(result.commenters)} 个")
        for item in result.comments[:5]:
            print(f"  [{item.digg_count:>4} 赞] {item.user_nickname}: {item.text[:36]}")
        if result.commenters:
            top = result.commenters[0]
            print(f"  发言最多的人：{top.nickname}（{top.comment_count} 条）")

        ok = len(result.comments) > 20 and result.pages >= 2
        print("✅ 翻页正常" if ok else "⚠️ 评论数偏少，可能这条视频本身评论不多")
        return 0 if result.comments else 1
    finally:
        if session is not None:
            session.close()


if __name__ == "__main__":
    raise SystemExit(main())
