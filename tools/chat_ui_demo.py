"""用本地假模型把「问答页」整条链路真跑一遍，并截图（选视频 + 自由聊天两态）。

    python tools/chat_ui_demo.py            # 跑完清理临时供应商/会话，并恢复原设置
    python tools/chat_ui_demo.py --keep     # 保留供应商（想自己接着点的时候用）

转写用临时库，不依赖、也不改动 data/transcripts；主题/供应商等设置跑完还原。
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
from services.transcribe.models import Segment, Transcript  # noqa: E402
from services.transcribe.store import TranscriptStore  # noqa: E402
from utils import config_store  # noqa: E402
from utils.console import setup_console  # noqa: E402

setup_console()

mb.showinfo = lambda *a, **k: None
mb.showwarning = lambda *a, **k: None
mb.showerror = lambda *a, **k: None

QUESTION = "豆包 Agent 省了多少钱？剪映自动字幕要注意什么？"


def seed(store: TranscriptStore) -> list:
    rows = [
        ("920000000000000001", "豆包 Agent 做详情页，一季度省三万", "小北",
         "我们用豆包 Agent 做商品详情页，一个季度省了三万块钱。流程是让 Agent 读卖点再出文案。"),
        ("920000000000000002", "剪映自动字幕的三个设置", "阿柯",
         "剪映自动字幕要先识别再校对，重点检查断句和错别字，最后统一字号。"),
        ("920000000000000003", "新人剪辑思路", "李狗狗",
         "新人剪辑别堆转场，先把故事讲顺，开头三秒给结论。"),
    ]
    for aweme_id, title, author, text in rows:
        store.save(Transcript(
            aweme_id=aweme_id, title=title, author=author, duration_s=40.0,
            text=text,
            segments=[Segment(0.0, 20.0, text[: len(text) // 2]),
                      Segment(20.0, 40.0, text[len(text) // 2:])],
        ))
    return [row[0] for row in rows]


def wait_reply(app, chat, timeout: float = 40.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.update()
        if not chat._running:
            return
        time.sleep(0.05)
    raise TimeoutError("模型没有在预期时间内返回")


def main() -> int:
    keep = "--keep" in sys.argv
    snapshot = dict(config_store.load())

    from gui import theme
    from gui.app import DouyinApp
    from services.chat.models import Provider

    temp = tempfile.TemporaryDirectory(prefix="chat_ui_")
    store = TranscriptStore(Path(temp.name))
    ids = seed(store)

    server = MockLLMServer().start()
    print(f"假模型：{server.base_url}")

    app = DouyinApp()
    app.geometry("1320x860")
    app.transcript_store = store
    app.update()
    if theme._THEME_MODE != "dark":
        app.toggle_theme()
        app.update()

    chat = app.chat_page
    for old in chat.service.providers():
        if old.name == "本地假模型":
            for conversation in chat.service.store.list_conversations():
                if conversation.provider_id == old.id:
                    chat.service.store.delete_conversation(conversation.id)
            chat.service.delete_provider(old.id)

    provider = chat.service.save_provider(Provider(
        name="本地假模型", base_url=server.base_url, api_key=API_KEY,
    ))
    count = chat.service.sync_models(provider.id)
    print(f"供应商 {provider.name} · 拉到 {count} 个模型")

    chat.refresh_providers()
    chat.provider_var.set(provider.name)
    chat._on_provider_change()
    chat.model_var.set("mock-chat")

    chat.set_picked(ids)
    app._select("chat")
    app.update()
    print("范围：", chat.scope_label.cget("text"))
    assert "已选 3 条" in chat.scope_label.cget("text")

    chat.question.delete("1.0", "end")
    chat.question.insert("1.0", QUESTION)
    chat._on_send()

    started = time.time()
    wait_reply(app, chat)
    app.update()

    content = chat.chat_text.get("1.0", "end")
    assert "[1]" in content, "回复里没有引用编号"
    assert chat.cite_list.size() > 0, "引用列表是空的"
    assert {c.aweme_id for c in chat._citations} <= set(ids)
    print(f"问答完成：{time.time() - started:.1f} 秒 · 引用 {chat.cite_list.size()} 条")

    # 引用跳转：把浏览器打开动作换成记录，确认点的是对应作品
    import gui.pages.chat_page as chat_module

    opened: list[str] = []
    chat_module.webbrowser.open = lambda url, *a, **k: opened.append(url) or True
    chat.cite_list.selection_set(0)
    chat._open_citation()
    first = chat._citations[0]
    assert opened and first.aweme_id in opened[0], f"引用没跳对：{opened}"
    print("引用跳转：", opened[0])

    def shoot(path: Path) -> None:
        from PIL import ImageGrab

        # 截图前把窗口提到最前，避免微信/钉钉悬浮窗、输入法候选框盖在界面上。
        app.lift()
        app.attributes("-topmost", True)
        app.update_idletasks()
        app.update()
        time.sleep(0.35)
        x, y = app.winfo_rootx(), app.winfo_rooty()
        ImageGrab.grab(bbox=(x, y, x + app.winfo_width(), y + app.winfo_height())).save(path)
        app.attributes("-topmost", False)
        print("截图：", path)

    shoot(ROOT / "docs" / "shot_chat_answer.png")

    # ---------------- 自由聊天 + 浅色主题 + Markdown 渲染 + 复制 ----------------
    if theme._THEME_MODE != "light":
        app.toggle_theme()
        app.update()
    chat._on_scope_change("free")
    assert "不检索转写" in chat.scope_label.cget("text")

    chat.question.delete("1.0", "end")
    chat.question.insert("1.0", "用一句话解释什么是 RAG，再给一个电商场景的例子。")
    chat._on_send()
    wait_reply(app, chat)
    app.update()

    tags = chat.chat_text.tag_names()
    assert "h2" in tags and chat.chat_text.tag_ranges("h2"), "Markdown 标题没渲染"
    assert chat.chat_text.tag_ranges("bullet"), "列表没渲染"
    assert chat.chat_text.tag_ranges("codeblock"), "代码块没渲染"
    assert chat.chat_text.tag_cget("assistant", "foreground").lower() == \
        theme.TEXT.lower(), "浅色主题下正文颜色没跟随"

    chat._copy_answer()
    copied = app.clipboard_get()
    assert copied == chat._last_markdown and "## " in copied, "复制内容不是 Markdown 原文"
    print(f"复制 Markdown 校验通过（{len(copied)} 字）")

    shoot(ROOT / "docs" / "shot_chat_free_light_clean.png")

    if not keep:
        for conversation in chat.service.store.list_conversations():
            if conversation.provider_id == provider.id:
                chat.service.store.delete_conversation(conversation.id)
        chat.service.delete_provider(provider.id)
        chat.refresh_providers()
        print("临时供应商与会话已清理")

    app.destroy()
    server.stop()
    temp.cleanup()
    config_store.save(snapshot)
    print("设置已恢复")
    print("✅ 问答页端到端（真 HTTP + SSE）验证通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
