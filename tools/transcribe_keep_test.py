"""验证「保留音频」开关：开着时文件应落到 data/audio_keep，且不被清掉。

    python tools/transcribe_keep_test.py 7699679823538572582
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils.console import setup_console  # noqa: E402

setup_console()


def main() -> int:
    ids = [arg for arg in sys.argv[1:] if arg.isdigit()]
    if not ids:
        print("用法：transcribe_keep_test.py <aweme_id>")
        return 2

    from services.transcribe.service import TranscribeOptions, TranscribeService
    from services.transcribe.store import TranscriptStore
    from utils.paths import DATA_DIR

    keep_dir = DATA_DIR / "audio_keep"
    before = set(path.name for path in keep_dir.glob("*")) if keep_dir.exists() else set()

    report = TranscribeService(
        store=TranscriptStore(), on_event=lambda text: print("  ", text)
    ).run(TranscribeOptions(
        aweme_ids=ids, model="small", audio_source="mp4",
        autosummary=False, keep_audio=True, headless=True,
    ))
    print("-" * 50)
    print(f"成功 {report.ok} · 失败 {len(report.failed)}")
    after = set(path.name for path in keep_dir.glob("*")) if keep_dir.exists() else set()
    added = sorted(after - before)
    print(f"audio_keep 新增：{added or '（无）'}")
    if not added:
        print("⛔ 开了保留音频，却没有文件留下")
        return 1
    for name in added:
        path = keep_dir / name
        print(f"  {name} {path.stat().st_size / 1024 / 1024:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
