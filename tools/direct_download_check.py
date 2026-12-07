"""直链下载自检：新链接能下、签名改坏会失败、下下来的 mp4 能读出时长。

跑法：python tools/direct_download_check.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.api import DouyinApi  # noqa: E402
from core.browser import launch  # noqa: E402
from services.blogger.models import VideoItem  # noqa: E402
from services.download.service import DownloadOptions, VideoDownloadJob  # noqa: E402
from services.transcribe.audio import media_duration  # noqa: E402

AWEME = "7699335367383616777"


def tamper(url: str) -> str:
    from urllib.parse import urlsplit, urlunsplit

    parts = urlsplit(url)
    segments = parts.path.split("/")
    for index, segment in enumerate(segments):
        if len(segment) >= 24 and all(ch in "0123456789abcdefABCDEF" for ch in segment):
            segments[index] = ("0" if segment[0] != "0" else "1") + segment[1:]
            break
    return urlunsplit((parts.scheme, parts.netloc, "/".join(segments),
                       parts.query, parts.fragment))


def main() -> int:
    session = launch(headless=True)
    try:
        api = DouyinApi(session, on_event=lambda text: None)
        api.open_video(AWEME)
        item = VideoItem.from_aweme((api.detail(AWEME).get("aweme_detail") or {}))
        if not item.play_url:
            print("没拿到直链")
            return 1
    finally:
        session.close()

    out_dir = Path(tempfile.mkdtemp(prefix="direct_dl_"))
    bad = VideoDownloadJob(
        DownloadOptions(url=tamper(item.play_url), out_dir=out_dir, title="坏签名"),
    ).run()
    assert not bad.ok, "改坏的签名不应该下载成功"
    print("坏签名：按预期失败 →", bad.error[:60])

    good = VideoDownloadJob(
        DownloadOptions(url=item.play_url, out_dir=out_dir, title=item.desc[:30]),
    ).run()
    assert good.ok and good.path and good.path.exists(), good.error
    size_mb = good.path.stat().st_size / 1024 / 1024
    assert size_mb > 1, size_mb
    duration = media_duration(good.path)
    print(f"新链接：{good.path.name} · {size_mb:.1f} MB · {duration:.0f} 秒")
    assert duration > 5

    for path in out_dir.glob("*"):
        path.unlink()
    out_dir.rmdir()
    print("✅ 直链下载自检通过（临时文件已清理）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
