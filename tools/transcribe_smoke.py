"""转写链路冒烟：真开浏览器取详情 → 下音频 → 本地 whisper → 落缓存。

    python tools/transcribe_smoke.py 7699335367383616777 7704282265517346074

跑完检查：``data/transcripts/`` 有 JSON、``data/audio/`` 默认是空的（不保留音频）。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils import config_store  # noqa: E402
from utils.console import setup_console  # noqa: E402

setup_console()

DEFAULT_IDS = ["7699335367383616777", "7704282265517346074", "7699110977556565233"]


def main() -> int:
    ids = [arg for arg in sys.argv[1:] if arg.isdigit()] or DEFAULT_IDS
    conf = config_store.load()

    from services.transcribe.service import (
        AUDIO_DIR,
        MODEL_DIR,
        TranscribeOptions,
        TranscribeService,
    )
    from services.transcribe.store import TranscriptStore

    store = TranscriptStore()
    print(f"转写 {len(ids)} 条：{ids}")
    print(f"模型 {conf.get('whisper_model')} · 音源 {conf.get('audio_source')} · "
          f"保留音频 {conf.get('keep_audio')}")

    started = time.time()
    report = TranscribeService(
        store=store,
        on_event=lambda text: print("  ", text),
    ).run(TranscribeOptions(
        aweme_ids=ids,
        model=str(conf.get("whisper_model") or "small"),
        audio_source=str(conf.get("audio_source") or "mp4"),
        autosummary=False,
        keep_audio=bool(conf.get("keep_audio", False)),
        headless=True,
        min_interval=float(conf.get("min_interval", 1.2)),
    ))

    print("-" * 60)
    print(f"成功 {report.ok} · 复用 {report.cached} · 失败 {len(report.failed)} · "
          f"{report.elapsed_s:.1f} 秒")
    if report.error:
        print("⛔", report.error)

    ok_all = True
    for item in report.items:
        path = store.path(item.aweme_id)
        print(f"{'✅' if item.ok else '❌'} {item.aweme_id} {item.title[:24]:24s} "
              f"{item.chars:6,d} 字  {item.seconds:5.1f}s  缓存={path.exists()}")
        if item.ok:
            transcript = store.load(item.aweme_id)
            if transcript:
                print(f"    {transcript.text[:60]}")
        ok_all = ok_all and item.ok

    leftovers = list(AUDIO_DIR.glob("*")) if AUDIO_DIR.exists() else []
    print(f"data/audio 残留文件：{len(leftovers)} 个"
          f"{'（应为 0，除非开了保留音频）' if not conf.get('keep_audio') else ''}")

    print(f"总用时 {time.time() - started:.1f} 秒 · 模型目录 {MODEL_DIR}")
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
