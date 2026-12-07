"""验「生成要点」这条 UI 链路（本地假模型，临时转写目录，不动真实数据）。

    python tools/summary_ui_demo.py

流程与界面完全一致：app.start_summarize → _summarizer → SummaryService → HTTP →
写回缓存 → 转写页「要点」视图。截图存 docs/shot_transcribe_points.png。
"""

from __future__ import annotations

import sys
import tempfile
import time
import tkinter.messagebox as mb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from mock_llm import API_KEY, MockLLMServer  # noqa: E402
from utils.console import setup_console  # noqa: E402

setup_console()

mb.showinfo = lambda *a, **k: None
mb.showwarning = lambda *a, **k: None
mb.showerror = lambda *a, **k: None


def main() -> int:
    from gui import theme
    from gui.app import DouyinApp
    from services.chat.models import Provider
    from services.transcribe.store import TranscriptStore

    real_store = TranscriptStore()
    records = real_store.load_many()
    if not records:
        print("⛔ 没有本地转写可用来演示")
        return 2

    temp_dir = tempfile.TemporaryDirectory(prefix="summary_demo_")
    temp_store = TranscriptStore(Path(temp_dir.name))
    source = records[0]
    # 挑内容最长的一条，要点才好看
    source = max(records, key=lambda item: item.chars)
    source.summary = None
    temp_store.save(source)
    aweme_id = source.aweme_id
    print(f"用 {aweme_id}（{source.chars:,} 字）演示要点生成")

    server = MockLLMServer().start()
    app = DouyinApp()
    app.geometry("1320x860")
    app.update()
    if theme._THEME_MODE != "dark":
        app.toggle_theme()
        app.update()

    provider = app.chat_service.save_provider(Provider(
        name="本地假模型", base_url=server.base_url, api_key=API_KEY,
    ))
    app.chat_service.sync_models(provider.id)
    app.settings["chat_provider_id"] = provider.id
    app.settings["chat_model"] = "mock-chat"

    app.transcript_store = temp_store
    app.transcribe_page._transcripts.clear()
    app.start_summarize([aweme_id])

    deadline = time.time() + 30
    while time.time() < deadline:
        app.update()
        if not app.busy:
            break
        time.sleep(0.05)
    app.update()
    if app.busy:
        raise TimeoutError("要点生成没结束")

    saved = temp_store.load(aweme_id)
    assert saved is not None and saved.has_summary, "要点没写回缓存"
    print("要点字段：", " / ".join(saved.summary.keys()))
    print("要点预览：", saved.points_text()[:120])

    page = app.transcribe_page
    page._current_key = aweme_id
    page.seg_view.set("points")
    page._render_view("points")
    app.update()

    body = page.body_text.get("1.0", "end")
    assert "一句话总结" in body and "要点" in body, "要点视图没渲染出来"

    out = ROOT / "docs" / "shot_transcribe_points.png"
    from PIL import ImageGrab

    app.update_idletasks()
    x, y = app.winfo_rootx(), app.winfo_rooty()
    ImageGrab.grab(bbox=(x, y, x + app.winfo_width(), y + app.winfo_height())).save(out)
    print("截图：", out)

    app.chat_service.delete_provider(provider.id)
    app.destroy()
    server.stop()
    temp_dir.cleanup()
    print("✅ 要点链路（真 HTTP）验证通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
