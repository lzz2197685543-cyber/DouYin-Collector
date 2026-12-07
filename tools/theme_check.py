"""主题切换回归：新页面在深/浅之间来回切两次不能报错、颜色要跟着变。"""

from __future__ import annotations

import sys
import tkinter.messagebox as mb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

mb.showinfo = lambda *a, **k: None
mb.showwarning = lambda *a, **k: None
mb.showerror = lambda *a, **k: None

from gui import theme  # noqa: E402
from gui.app import DouyinApp  # noqa: E402


def main() -> int:
    app = DouyinApp()
    app.update()
    app._select("transcribe")
    app.update()

    page = app.transcribe_page
    start_mode = theme._THEME_MODE
    start_bg = page.input_text.cget("bg")
    print(f"起始主题 {start_mode}，输入框 {start_bg}")

    app.toggle_theme()
    app.update()
    other_bg = page.input_text.cget("bg")
    print(f"切到 {theme._THEME_MODE}，输入框 {other_bg}")
    assert other_bg != start_bg, "切换后颜色没变"

    app.toggle_theme()
    app.update()
    print(f"切回 {theme._THEME_MODE}，输入框 {page.input_text.cget('bg')}")
    assert page.input_text.cget("bg") == start_bg, "切回来颜色没复原"
    assert page.model_box.cget("style") == "Dark.TCombobox"

    app._select("chat")
    app.update()
    chat = app.chat_page
    assert chat.chat_text.cget("bg") == theme.CARD
    assert chat.provider_box.cget("style") == "Dark.TCombobox"

    # 问答正文的 tag 颜色必须跟着主题走（浅色主题下曾经是白字白底）
    fg = chat.chat_text.tag_cget("assistant", "foreground")
    print(f"正文 tag 前景 = {fg}，主题正文 = {theme.TEXT}")
    assert fg.lower() == theme.TEXT.lower()
    assert chat.chat_text.tag_cget("user", "foreground") in (
        "#7FB2FF", theme.RED,
    )
    app.toggle_theme()
    app.update()
    fg2 = chat.chat_text.tag_cget("assistant", "foreground")
    print(f"切到 {theme._THEME_MODE} 后正文 tag 前景 = {fg2}")
    assert fg2.lower() == theme.TEXT.lower() and fg2 != fg
    app.destroy()
    print("✅ 主题切换正常")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
