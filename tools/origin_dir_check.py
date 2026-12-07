"""验证「从博主结果页转写」真的落到 <博主>/转写（用缓存，不联网）。"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.blogger.job import CrawlOutcome  # noqa: E402
from services.transcribe.store import TranscriptStore  # noqa: E402
from utils.paths import EXPORT_DIR  # noqa: E402


def main() -> int:
    import tkinter.messagebox as mb

    mb.showinfo = lambda *a, **k: None
    mb.showwarning = lambda *a, **k: None

    from gui.app import DouyinApp

    app = DouyinApp()
    app.geometry("1000x700")
    app.update()

    ids = TranscriptStore().ids()[:3]
    if not ids:
        print("没有转写缓存")
        return 1
    page = app.result_page
    page.outcome = CrawlOutcome(
        ok=True, export_path=EXPORT_DIR / "宁夏博物馆" / "作品.csv",
    )
    root = page.origin_root()
    print("来源目录：", root)

    app.start_transcribe(ids, out_root=root)
    deadline = time.time() + 60
    while app.busy and time.time() < deadline:
        app.update()
        time.sleep(0.05)
    app.update()

    target = Path(root) / "转写"
    files = sorted(p.name for p in target.glob("*"))
    print("转写目录：", target)
    print("文件：", files[:6], "共", len(files))
    assert (target / "转写汇总.csv").exists()
    assert any(name.endswith(".txt") for name in files)
    app.destroy()
    print("✅ 博主目录转写落盘通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
