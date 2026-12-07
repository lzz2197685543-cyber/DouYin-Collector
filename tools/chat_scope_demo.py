"""验证「提示词可配置」和「选指定视频问答」，并截两张弹窗图。

用临时转写库，不碰 data/transcripts 里你自己的内容。
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.transcribe.models import Segment, Transcript  # noqa: E402
from services.transcribe.store import TranscriptStore  # noqa: E402
from utils import config_store  # noqa: E402
from utils.console import setup_console  # noqa: E402

setup_console()


def shot(widget, name: str) -> None:
    from PIL import ImageGrab

    widget.lift()
    widget.attributes("-topmost", True)
    widget.update()
    widget.update_idletasks()
    time.sleep(0.6)
    x, y = widget.winfo_rootx(), widget.winfo_rooty()
    ImageGrab.grab(bbox=(x, y, x + widget.winfo_width(), y + widget.winfo_height())).save(
        ROOT / "docs" / name
    )
    widget.attributes("-topmost", False)
    print("截图：", ROOT / "docs" / name)


def _seed(store: TranscriptStore):
    rows = [
        ("900000000000000001", "豆包 Agent 做详情页，一季度省三万", "小北", 
         "我们用豆包 Agent 做商品详情页，一个季度省了三万块钱。流程是先让 Agent 读卖点，再出文案和排版。"),
        ("900000000000000002", "剪映自动字幕的三个设置", "阿柯",
         "剪映自动字幕要先识别再校对，注意断句和标点。识别完记得统一改错别字。"),
        ("900000000000000003", "自媒体新人剪辑思路", "李狗狗",
         "新人剪辑别堆转场，先把故事讲顺。开头三秒给结论，中间给证据，结尾给行动。"),
    ]
    for index, (aweme_id, title, author, text) in enumerate(rows):
        store.save(Transcript(
            aweme_id=aweme_id, title=title, author=author, duration_s=40.0 + index,
            text=text,
            segments=[Segment(0.0, 20.0, text[: len(text) // 2]),
                      Segment(20.0, 40.0 + index, text[len(text) // 2:])],
        ))
    return [row[0] for row in rows]


def main() -> int:
    snapshot = dict(config_store.load())
    import tkinter.messagebox as mb

    mb.showinfo = lambda *a, **k: None
    mb.showwarning = lambda *a, **k: None

    from gui import theme
    from gui.app import DouyinApp
    from gui.pages import chat_extras
    from services.chat import prompts

    temp = tempfile.TemporaryDirectory(prefix="chat_scope_")
    store = TranscriptStore(Path(temp.name))
    ids = _seed(store)

    app = DouyinApp()
    app.geometry("1320x860+40+30")
    app.transcript_store = store
    app.update()
    if theme._THEME_MODE != "dark":
        app.toggle_theme()
        app.update()
    app._select("chat")
    app.update()
    chat = app.chat_page
    chat.set_single(ids[0], "豆包 Agent 做详情页，一季度省三万")
    app.update()
    shot(app, "shot_chat.png")

    # 1) 提示词弹窗：三个 tab 都能改 → 保存 → 生效 → 恢复默认
    dialog = chat_extras.PromptDialog(chat, chat)
    app.update()
    dialog.text.delete("1.0", "end")
    dialog.text.insert("1.0", "你是严格的短视频编辑，只输出三条要点，每条一行，不加引用。")
    dialog._refresh_status()
    dialog._switch("summary")
    app.update()
    dialog.text.delete("1.0", "end")
    dialog.text.insert(
        "1.0",
        "视频《{title}》（作者 {author}，{duration:.0f} 秒）转写如下：\n{text}\n"
        "只输出 JSON，字段：一句话总结、主题、要点。",
    )
    dialog._refresh_status()
    app.update()
    shot(dialog, "shot_chat_prompt.png")
    dialog._save()
    app.update()
    assert "严格的短视频编辑" in prompts.material_system()
    assert "只输出 JSON，字段" in prompts.summary_user_template()
    assert "{title}" in prompts.summary_user_template()
    print("提示词已保存并生效：", prompts.material_system()[:24])
    prompts.reset()
    assert prompts.material_system() == prompts.DEFAULT_MATERIAL
    assert prompts.summary_user_template() == prompts.DEFAULT_SUMMARY_USER

    # 2) 选视频弹窗：勾两条 → 确定
    picker = chat_extras.VideoPickerDialog(chat, [], store=store)
    app.update()
    shot(picker, "shot_chat_pick.png")
    picked_ids = [ids[0], ids[2]]
    for key in picked_ids:
        picker._toggle(key)
    print("已勾选：", picker.count_label.cget("text"))
    picker._ok()
    app.update()
    assert set(picker.result) == set(picked_ids), picker.result

    # 3) 页面上切到「选视频…」并检查范围文案
    chat._picked_ids = list(picked_ids)
    chat.scope = "pick"
    chat.seg_scope.set("pick")
    chat.btn_pick.pack(side="left", padx=(8, 0))
    chat._update_scope_label()
    app.update()
    print("范围文案：", chat.scope_label.cget("text"))
    assert "已选 2 条" in chat.scope_label.cget("text")
    # 4) 结果页多选「去问答」应预填到「选视频」
    app.open_chat(list(reversed(picked_ids)))
    app.update()
    print("多选去问答：", chat.scope_label.cget("text"))
    assert chat.scope == "pick" and set(chat._picked_ids) == set(picked_ids)

    collected = app.collect_transcripts("pick", chat._picked_ids)
    assert {item.aweme_id for item in collected} == set(picked_ids)

    app.destroy()
    temp.cleanup()
    config_store.save(snapshot)
    print("✅ 提示词 + 选视频 通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
