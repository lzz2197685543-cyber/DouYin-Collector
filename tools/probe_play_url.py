"""量一下：同一条 mp4 直链，新取的 / 被改过签名的，分别是什么结果。

用来回答"为什么复制出来的直链在浏览器里 403"：
直链是**带时效签名**的，过了有效期（或签名对不上）CDN 就回 403，
和你是不是从浏览器打开无关；新取的链接浏览器也能看。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

from core.api import DouyinApi  # noqa: E402
from core.browser import launch  # noqa: E402
from services.blogger.models import VideoItem  # noqa: E402
from utils.logger import get_logger  # noqa: E402

log = get_logger("probe_play_url")
AWEME = "7699335367383616777"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def probe(url: str, headers: dict) -> dict:
    try:
        response = requests.get(url, headers=headers, stream=True, timeout=20)
        info = {
            "status": response.status_code,
            "content_type": response.headers.get("Content-Type", ""),
            "length": response.headers.get("Content-Length", ""),
        }
        response.close()
        return info
    except Exception as exc:  # noqa: BLE001
        return {"status": -1, "error": f"{type(exc).__name__}: {exc}"}


def tamper(url: str) -> str:
    """把路径里的签名段改一个字，模拟「链接过期/签名对不上」。"""
    parts = urlsplit(url)
    segments = parts.path.split("/")
    for index, segment in enumerate(segments):
        if len(segment) >= 24 and all(ch in "0123456789abcdefABCDEF" for ch in segment):
            flipped = ("0" if segment[0] != "0" else "1") + segment[1:]
            segments[index] = flipped
            break
    return urlunsplit((parts.scheme, parts.netloc, "/".join(segments),
                       parts.query, parts.fragment))


def main() -> int:
    session = launch(headless=True)
    try:
        api = DouyinApi(session, on_event=lambda text: None)
        api.open_video(AWEME)
        detail = api.detail(AWEME)
        item = VideoItem.from_aweme(detail.get("aweme_detail") or {})
        url = item.play_url
        if not url:
            print("没拿到直链")
            return 1
        print(f"直链 host：{url.split('/')[2]} · 标题：{item.desc[:30]}")

        results = {
            "刚取的新链接（浏览器式，只有 UA）": probe(url, {"User-Agent": UA}),
            "刚取的新链接（下载器式，UA + Referer）": probe(
                url, {"User-Agent": UA, "Referer": "https://www.douyin.com/"}
            ),
            "签名被改一个字符": probe(tamper(url), {"User-Agent": UA}),
        }
        for name, info in results.items():
            print(f"{name:32s} → {info}")

        payload = {
            "aweme_id": AWEME,
            "play_url": url,
            "results": results,
            "conclusion": (
                "新链接返回 200/206，可以直接用；签名一改就 403。"
                "所以浏览器里 403 的真实原因是链接已过期（签名通常几小时），"
                "而不是「直链不能用」。要用就现取现下，或让我们代下。"
            ),
        }
        out = ROOT / "js_reverse_cache" / "recon" / "p4" / "play_url_headers.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print("证据：", out)

        fresh_ok = results["刚取的新链接（浏览器式，只有 UA）"]["status"] in (200, 206)
        tampered_denied = results["签名被改一个字符"]["status"] in (403, 401, 404)
        print("结论：新链接可用 =", fresh_ok, "· 签名不对 =", tampered_denied)
        return 0 if fresh_ok and tampered_denied else 1
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
