"""用用户真实配好的供应商，在问答页上真跑一轮并截图。

和 chat_ui_demo 的区别：那个用本地假模型（不花钱），这个走真端点，
验证「界面 → 服务 → 真 HTTP/SSE → Markdown 渲染 → 复制」整条链路。

    python tools/chat_real_demo.py
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from gui.app import DouyinApp  # noqa: E402
from services.chat.store import ChatStore  # noqa: E402
from services.transcribe.models import Segment, Transcript  # noqa: E402
from services.transcribe.store import TranscriptStore  # noqa: E402
from utils import config_store  # noqa: E402

PREFERRED_PROVIDER = "codex666ai"
PREFERRED_MODEL = "deepseek-v4.1-flash"
QUESTION = "豆包 Agent、剪映字幕、新人剪辑，这三条分别讲了什么？"


def wait_reply(app, chat, timeout: float = 120.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.update()
        if not chat._running:
            return
        time.sleep(0.05)
    raise TimeoutError("真实模型没有在预期时间内返回")


def main() -> int:
    store = ChatStore()
    before = {c.id for c in store.list_conversations()}
    snapshot = dict(config_store.load())

    temp = tempfile.TemporaryDirectory(prefix="chat_real_")
    tstore = TranscriptStore(Path(temp.name))
    ids = []
    for aweme_id, title, author, text in (
        ("940000000000000001", "豆包 Agent 做详情页", "小北",
         "我们用豆包 Agent 做商品详情页，一个季度省了三万块钱。"),
        ("940000000000000002", "剪映自动字幕的三个设置", "阿柯",
         "剪映自动字幕要先识别再校对，重点检查断句和错别字。"),
        ("940000000000000003", "新人剪辑思路", "李狗狗",
         "新人剪辑别堆转场，先把故事讲顺，开头三秒给结论。"),
    ):
        tstore.save(Transcript(
            aweme_id=aweme_id, title=title, author=author, duration_s=35.0,
            text=text, segments=[Segment(0.0, 35.0, text)],
        ))
        ids.append(aweme_id)

    app = DouyinApp()
    app.geometry("1320x860+40+30")
    app.transcript_store = tstore
    app.update()
    app._select("chat")
    app.update()

    chat = app.chat_page
    chat.refresh_providers()
    names = list(chat.provider_box.cget("values"))
    print("供应商下拉：", names)
    assert names, "界面里没有供应商"
    name = PREFERRED_PROVIDER if PREFERRED_PROVIDER in names else names[0]
    chat.provider_var.set(name)
    chat._on_provider_change()
    app.update()

    models = list(chat.model_box.cget("values"))
    print("模型下拉：", models)
    assert models, "没有可用模型（先点「拉取模型」）"
    model = PREFERRED_MODEL if PREFERRED_MODEL in models else models[0]
    chat.model_var.set(model)
    app.update()

    chat.set_picked(ids)
    print("范围：", chat.scope_label.cget("text"))

    chat.question.delete("1.0", "end")
    chat.question.insert("1.0", QUESTION)
    started = time.time()
    chat._on_send()
    wait_reply(app, chat)
    app.update()
    elapsed = time.time() - started

    content = chat._last_markdown.strip()
    print(f"真实回答：{len(content)} 字 · {elapsed:.1f} 秒 · 引用 {len(chat._citations)} 条")
    print(content[:400] + ("…" if len(content) > 400 else ""))
    assert content, "回答为空"
    assert chat._citations, "没有引用"

    rendered_tags = chat.chat_text.tag_names()
    used = [tag for tag in ("h1", "h2", "h3", "bullet", "bold", "codeblock")
            if chat.chat_text.tag_ranges(tag)]
    print("渲染出的 Markdown tag：", used)
    assert used, "回答没有被渲染成 Markdown"

    chat._copy_answer()
    copied = app.clipboard_get()
    assert copied == chat._last_markdown
    print(f"复制 Markdown：{len(copied)} 字，与回答一致")

    out = ROOT / "docs" / "shot_chat_real.png"
    from PIL import ImageGrab

    app.lift()
    app.attributes("-topmost", True)
    app.update_idletasks()
    x, y = app.winfo_rootx(), app.winfo_rooty()
    ImageGrab.grab(bbox=(x, y, x + app.winfo_width(), y + app.winfo_height())).save(out)
    app.attributes("-topmost", False)
    print("截图：", out)

    app.destroy()
    temp.cleanup()
    config_store.save(snapshot)

    # 只删这次测试新产生的会话，用户原来的不动
    after = store.list_conversations()
    removed = 0
    for conversation in after:
        if conversation.id not in before:
            store.delete_conversation(conversation.id)
            removed += 1
    print(f"清理测试会话 {removed} 条（原有会话保留）")
    print("✅ 真实供应商 · 问答页链路通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
