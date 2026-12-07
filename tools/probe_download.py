"""验证视频下载通道：真下两个 mp4 下来，检查文件头和大小。

抖音的直链是带时效签名的 CDN 链接，光看代码不能确定能不能下 ——
Referer 少一个字、Range 头写法不同都可能 403。所以这里真下一遍。

    python tools/probe_download.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils.console import setup_console  # noqa: E402

setup_console()

from services.blogger.downloader import VideoDownloader  # noqa: E402
from services.blogger.models import VideoItem  # noqa: E402


def main() -> int:
    sample = ROOT / "js_reverse_cache" / "samples" / "post_page_1.json"
    data = json.loads(sample.read_text(encoding="utf-8"))
    items = [VideoItem.from_aweme(a) for a in data.get("aweme_list") or []]
    videos = [i for i in items if not i.is_image_post][:2]
    if not videos:
        print("样本里没有视频条目")
        return 2

    out_dir = ROOT / "data" / "tmp_download"
    downloader = VideoDownloader(out_dir, concurrency=2, on_event=print)
    report = downloader.download(videos)

    print("-" * 60)
    print(f"成功 {report.ok} / 跳过 {report.skipped} / 失败 {len(report.failed)}")

    ok = True
    for item in videos:
        matches = list(out_dir.glob(f"*_{item.aweme_id}_*"))
        if not matches:
            print(f"⛔ 没找到 {item.aweme_id} 的文件")
            ok = False
            continue
        path = matches[0]
        head = path.open("rb").read(12)
        # mp4 的 ftyp box 一般在偏移 4 处
        is_mp4 = b"ftyp" in head
        print(f"  {path.name}  {path.stat().st_size / 1024 / 1024:.2f} MB  "
              f"头字节={head[:12]!r} 是mp4={is_mp4}")
        ok = ok and is_mp4 and path.stat().st_size > 100 * 1024

    print("✅ 下载通道可用" if ok else "⛔ 下载通道有问题")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
