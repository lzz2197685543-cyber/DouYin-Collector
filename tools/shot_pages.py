"""重截「音频转写」页（含要点视图），用临时转写库撑场面，不碰真实数据。

    python tools/shot_pages.py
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


def shot(app, path: Path) -> None:
    from PIL import ImageGrab

    app.lift()
    app.attributes("-topmost", True)
    app.update()
    app.update_idletasks()
    time.sleep(0.6)
    x, y = app.winfo_rootx(), app.winfo_rooty()
    box = (x, y, x + app.winfo_width(), y + app.winfo_height())
    ImageGrab.grab(bbox=box).save(path)
    app.attributes("-topmost", False)
    print(f"截图：{path}")


def seed(store: TranscriptStore) -> list:
    rows = [
        ("930000000000000001", "AI 设计进入 Agent 2.0 时代", "设计研究室",
         "AI 设计进入 Agent 2.0 时代。以前的 AI 只是工具，你问一句它答一句；现在它可以自己读需求、拆步骤、调用素材库，把详情页从头到尾排一遍。这期用一个真实的电商案例演示：先让 Agent 读商品卖点，再生成主图和详情页结构，最后按平台规范导出。中间人只做两件事，给目标、做验收。他还提到，流程要固化成可复用的技能，下次换一个商品只要替换输入。这样一来，重复的排版、改字号、套模板都交给 Agent，人把时间花在判断上。视频后半段演示了失败案例：卖点写得含糊，Agent 生成的文案也会空泛，所以输入的质量仍然决定输出的上限。",
         {"一句话总结": "AI 设计从工具走向可复用的 Agent 工作流。",
          "主题": "AI 设计 Agent",
          "要点": ["Agent 可以接管重复的详情页排版", "把流程固化成可复用的技能"],
          "涉及数据": ["效率提升 3 倍"],
          "提到的工具": ["豆包 Agent", "即梦"],
          "可执行建议": ["先把详情页流程拆成固定步骤", "用 Agent 跑一遍再人工校对"],
          "金句": ["让 Agent 干重复活，人只做判断"]}),
        ("930000000000000002", "豆包 Agent 做详情页，一季度省三万", "小北",
         "我们用豆包 Agent 做商品详情页，一个季度省了三万块钱。", None),
        ("930000000000000003", "剪映自动字幕的三个设置", "阿柯",
         "剪映自动字幕要先识别再校对，重点检查断句和错别字。", None),
    ]
    out = []
    for aweme_id, title, author, text, summary in rows:
        item = Transcript(
            aweme_id=aweme_id, title=title, author=author, duration_s=374.0,
            text=text,
            segments=[Segment(0.0, 180.0, text[: len(text) // 2]),
                      Segment(180.0, 374.0, text[len(text) // 2:])],
            summary=summary,
        )
        store.save(item)
        out.append(item)
    return out


def main() -> int:
    import tkinter.messagebox as mb

    mb.showinfo = lambda *a, **k: None
    mb.showwarning = lambda *a, **k: None
    mb.showerror = lambda *a, **k: None

    from gui import theme
    from gui.app import DouyinApp

    snapshot = dict(config_store.load())
    temp = tempfile.TemporaryDirectory(prefix="shot_pages_")
    store = TranscriptStore(Path(temp.name))
    records = seed(store)

    app = DouyinApp()
    app.geometry("1320x860")
    app.transcript_store = store
    app.update()
    if theme._THEME_MODE != "dark":
        app.toggle_theme()
        app.update()

    page = app.transcribe_page
    page.begin(len(records))
    for index, record in enumerate(records, start=1):
        page.on_item({
            "aweme_id": record.aweme_id, "title": record.title,
            "chars": record.chars, "ok": True, "cached": True,
            "status": f"♻️ {record.chars:,} 字",
        })
    page.on_done({"ok": 0, "cached": len(records), "failed": 0,
                  "elapsed": 0.4, "error": ""})
    page._current_key = records[0].aweme_id
    page._render_view("text")
    for line in (
        "   ✅ 267 字 / 21.0 秒（2.4x 实时）",
        "   要点：AI 设计从工具走向可复用的 Agent 工作流",
        "📁 转写内容已保存：data/exports/音频转写",
    ):
        page.append_log(line, "ok" if line.strip().startswith(("✅", "📁")) else "info")

    app._select("transcribe")
    shot(app, ROOT / "docs" / "shot_transcribe.png")

    page.seg_view.set("points")
    page._render_view("points")
    shot(app, ROOT / "docs" / "shot_transcribe_points.png")

    app.destroy()
    temp.cleanup()
    config_store.save(snapshot)
    print("设置已恢复")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
