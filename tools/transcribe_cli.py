"""命令行转写：和界面走同一套 service，方便定时任务/排障。

    python tools/transcribe_cli.py 7699335367383616777
    python tools/transcribe_cli.py "https://www.douyin.com/video/7699335367383616777" --model medium
    python tools/transcribe_cli.py --audio ./a.mp3 --json

走视频 ID 需要登录态与浏览器；走本地文件/音频直链则完全离线。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils.console import setup_console  # noqa: E402

setup_console()

VIDEO_ID = re.compile(r"(\d{15,25})")


def _ids_from(values: list[str]) -> list[str]:
    ids: list[str] = []
    for value in values:
        match = VIDEO_ID.search(value)
        if match:
            ids.append(match.group(1))
    return ids


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="音频转写（与界面同一套实现）")
    parser.add_argument("targets", nargs="*", help="作品链接或 ID，可多个")
    parser.add_argument("--audio", action="append", default=[], help="本地音频文件，可多次给")
    parser.add_argument("--url", action="append", default=[], help="音频直链，可多次给")
    parser.add_argument("--model", default="", help="base / small / medium（默认读配置）")
    parser.add_argument("--source", default="", choices=["", "mp4", "music"], help="音源")
    parser.add_argument("--keep-audio", action="store_true", help="保留音频到 data/audio_keep")
    parser.add_argument("--no-summary", action="store_true", help="不生成要点")
    parser.add_argument("--json", action="store_true", help="额外输出 JSON 摘要")
    args = parser.parse_args(argv)

    from services.transcribe.service import TranscribeOptions, TranscribeService
    from services.transcribe.store import TranscriptStore
    from utils import config_store

    conf = config_store.load()
    store = TranscriptStore()
    service = TranscribeService(store=store, on_event=lambda text: print("  ", text))
    failed = 0
    summaries: list[dict] = []

    ids = _ids_from(args.targets)
    if ids:
        report = service.run(TranscribeOptions(
            aweme_ids=ids,
            model=args.model or str(conf.get("whisper_model") or "small"),
            audio_source=args.source or str(conf.get("audio_source") or "mp4"),
            autosummary=not args.no_summary,
            keep_audio=bool(args.keep_audio),
            headless=True,
        ))
        failed += len(report.failed)
        for item in report.items:
            summaries.append({
                "aweme_id": item.aweme_id, "title": item.title,
                "chars": item.chars, "ok": item.ok,
                "status": item.error or ("缓存" if item.cached else "完成"),
            })
        if report.error:
            print(f"⛔ {report.error}")
            return 1

    if args.audio or args.url:
        from services.chat.service import ChatService
        from services.transcribe.direct import DirectTranscriber
        from services.transcribe.engine import create_engine
        from services.transcribe.service import MODEL_DIR

        summarizer = None
        if not args.no_summary:
            try:
                summarizer = ChatService().summarizer(
                    str(conf.get("chat_provider_id") or ""), str(conf.get("chat_model") or "")
                )
            except Exception as exc:  # noqa: BLE001
                print(f"  （要点跳过：{exc}）")

        engine = create_engine(
            "local", model_size=args.model or str(conf.get("whisper_model") or "small"),
            download_root=MODEL_DIR,
        )
        transcriber = DirectTranscriber(
            engine, store=store, summarizer=summarizer,
            on_event=lambda text: print("  ", text),
            autosummary=summarizer is not None,
        )
        for kind, values in (("file", args.audio), ("url", args.url)):
            for item in transcriber.run(values, kind=kind):
                if item.ok:
                    summaries.append({
                        "aweme_id": item.key, "title": item.name,
                        "chars": item.chars, "ok": True, "status": "done",
                    })
                else:
                    failed += 1
                    summaries.append({
                        "aweme_id": item.key, "title": item.name,
                        "chars": 0, "ok": False, "status": item.error,
                    })

    if not ids and not args.audio and not args.url:
        parser.print_help()
        return 2

    print("-" * 60)
    for item in summaries:
        mark = "✅" if item["ok"] else "❌"
        print(f"{mark} {item['aweme_id']} {str(item['title'])[:34]:34s} {item['chars']:6,d} 字")
    print(f"共 {len(summaries)} 条 · 失败 {failed} · 缓存目录 data/transcripts")
    if args.json:
        print(json.dumps(summaries, ensure_ascii=False, indent=2))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
