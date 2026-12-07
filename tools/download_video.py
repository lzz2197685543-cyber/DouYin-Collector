"""命令行下载单条视频。

GUI 里「视频下载」就是这条链路（详情接口 → 直链 → 落盘），只是把日志打到终端：

    python tools/download_video.py "https://www.douyin.com/video/7666018772888619193"
    python tools/download_video.py 7666018772888619193 --out D:\\videos

为什么单条视频要单独做一个功能：作品表里的 `视频直链` **几小时就失效**，
想留一份就得当场下。详情接口能拿到新签的直链，连评论总数一起报出来
（省得为了看"多少评论"先把评论抓一遍）。

默认落到 `data/exports/视频下载/<作品ID>_<标题>.mp4`。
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
from services.download import DownloadOptions, VideoDownloadJob  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="抖音单条视频下载")
    parser.add_argument("target", help="视频链接（长链/短链/v.douyin.com）或 aweme_id")
    parser.add_argument("--out", default="", help="输出目录，默认 data/exports/视频下载")
    parser.add_argument("--headless", action="store_true", default=True,
                        help="无头浏览器（默认开）")
    parser.add_argument("--headed", dest="headless", action="store_false",
                        help="显示浏览器，排障用")
    args = parser.parse_args()

    aweme_id = urls.parse_video(args.target)
    outcome = VideoDownloadJob(
        DownloadOptions(
            aweme_id=aweme_id,
            out_dir=Path(args.out) if args.out else None,
            headless=bool(args.headless),
        ),
        on_event=print,
    ).run()

    if not outcome.ok:
        print(f"⛔ 下载失败：{outcome.error}")
        return 1
    print(f"✅ 已保存：{outcome.path}（{outcome.size / 1024 / 1024:.1f} MB）")
    if outcome.comment_count:
        print(f"   这条视频服务端统计共 {outcome.comment_count:,} 条评论")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
