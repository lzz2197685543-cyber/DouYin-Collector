"""「选视频」问答的端到端验证：临时转写库 + 本地假模型，真走 HTTP/SSE。

    python tools/chat_pick_flow.py

验的是：勾 2 条 → 只检索这 2 条 → 引用不越界。跑完删掉临时供应商与会话，
不碰 data/transcripts 和你的真实供应商。
"""

from __future__ import annotations

import sys
import tempfile
import time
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

QUESTION = "豆包 Agent 省了多少钱？剪映自动字幕要注意什么？"


def seed(store: TranscriptStore) -> list:
    rows = [
        ("910000000000000001", "豆包 Agent 做详情页", "小北",
         "我们用豆包 Agent 做商品详情页，一个季度省了三万块钱。流程是让 Agent 读卖点再出文案。"),
        ("910000000000000002", "剪映自动字幕设置", "阿柯",
         "剪映自动字幕要先识别再校对，重点检查断句和错别字，最后统一字号。"),
        ("910000000000000003", "新人剪辑思路", "李狗狗",
         "新人剪辑别堆转场，先把故事讲顺，开头三秒给结论。"),
    ]
    for aweme_id, title, author, text in rows:
        store.save(Transcript(
            aweme_id=aweme_id, title=title, author=author, duration_s=35.0,
            text=text,
            segments=[Segment(0.0, 18.0, text[: len(text) // 2]),
                      Segment(18.0, 35.0, text[len(text) // 2:])],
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
    snapshot = dict(config_store.load())
    import tkinter.messagebox as mb

    mb.showinfo = lambda *a, **k: None
    mb.showwarning = lambda *a, **k: None
    mb.showerror = lambda *a, **k: None

    from gui import theme
    from gui.app import DouyinApp
    from services.chat.models import Provider

    temp = tempfile.TemporaryDirectory(prefix="chat_pick_")
    store = TranscriptStore(Path(temp.name))
    ids = seed(store)

    server = MockLLMServer().start()
    app = DouyinApp()
    app.geometry("1320x860")
    app.transcript_store = store
    app.update()
    if theme._THEME_MODE != "dark":
        app.toggle_theme()
        app.update()

    chat = app.chat_page
    # 上一次异常退出可能留下同名的临时供应商，先清掉，免得选到旧端口
    for old in chat.service.providers():
        if old.name == "本地假模型":
            for conversation in chat.service.store.list_conversations():
                if conversation.provider_id == old.id:
                    chat.service.store.delete_conversation(conversation.id)
            chat.service.delete_provider(old.id)
    provider = chat.service.save_provider(Provider(
        name="本地假模型", base_url=server.base_url, api_key=API_KEY,
    ))
    chat.service.sync_models(provider.id)
    chat.refresh_providers()
    chat.provider_var.set(provider.name)
    chat._on_provider_change()
    chat.model_var.set("mock-chat")

    picked = [ids[0], ids[1]]
    chat._picked_ids = list(picked)
    chat.scope = "pick"
    chat.seg_scope.set("pick")
    chat.btn_pick.pack(side="left", padx=(8, 0))
    chat._update_scope_label()
    app._select("chat")
    app.update()
    print("范围：", chat.scope_label.cget("text"))
    assert "已选 2 条" in chat.scope_label.cget("text")

    chat.question.delete("1.0", "end")
    chat.question.insert("1.0", QUESTION)
    chat._on_send()
    wait_reply(app, chat)
    app.update()

    content = chat.chat_text.get("1.0", "end")
    if "[1]" not in content:
        print("回复：", content[:600].replace("\n", " "))
        print("引用：", len(chat._citations), "运行中：", chat._running)
    assert "[1]" in content, "回复里没有引用编号"
    cited = {item.aweme_id for item in chat._citations}
    print("引用作品：", sorted(cited), "共", len(cited), "条")
    assert cited and cited <= set(picked), f"引用越界：{cited}"
    assert ids[2] not in cited, "没勾的视频被检索进来了"

    from PIL import ImageGrab

    app.update_idletasks()
    x, y = app.winfo_rootx(), app.winfo_rooty()
    ImageGrab.grab(bbox=(x, y, x + app.winfo_width(), y + app.winfo_height())).save(
        ROOT / "docs" / "shot_chat_pick_answer.png"
    )
    print("截图：", ROOT / "docs" / "shot_chat_pick_answer.png")

    for conversation in chat.service.store.list_conversations():
        if conversation.provider_id == provider.id:
            chat.service.store.delete_conversation(conversation.id)
    chat.service.delete_provider(provider.id)

    app.destroy()
    server.stop()
    temp.cleanup()
    config_store.save(snapshot)
    print("✅ 选视频问答：引用只来自勾选的 2 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
