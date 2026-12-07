"""新页面几何自检：不抓数据，只看控件有没有真的画出来、画在看不见的地方没有。

模型没有眼睛，界面只能靠坐标验证（这个规矩在 README 里写过）。
输出格式：``名称 | mapped=x,y w×h``，任何 ``w=1`` / ``mapped 无`` 都是问题。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import tkinter.messagebox as mb  # noqa: E402

mb.showinfo = lambda *a, **k: None
mb.showwarning = lambda *a, **k: None
mb.showerror = lambda *a, **k: None
mb.askyesno = lambda *a, **k: True

from gui.app import DouyinApp  # noqa: E402


def probe(name: str, widget) -> None:
    widget.update_idletasks()
    mapped = widget.winfo_ismapped()
    print(f"{name:28s} | mapped={int(mapped)} "
          f"x={widget.winfo_x():4d} y={widget.winfo_y():4d} "
          f"{widget.winfo_width():4d}×{widget.winfo_height():4d}")


def main() -> int:
    app = DouyinApp()
    app.geometry("1320x860")
    app.update()
    app.update_idletasks()

    print("== 侧栏 ==")
    for key, item in app._nav_items.items():
        probe(key, item)

    print("\n== 结果页（转写列 + 工具条）==")
    app.open_crawl("blogger")
    app.update()
    page = app.result_page
    columns = page.tree.cget("columns")
    shown = page.tree.cget("displaycolumns")
    print("columns =", columns)
    print("display =", shown)
    print("表头 =", [page.tree.heading(c)["text"] for c in shown])
    probe("工具条", page.toolbar)
    probe("转写选中", page.btn_trans_sel)
    probe("转写全部", page.btn_trans_all)
    probe("生成要点", page.btn_summary)
    probe("导出转写", page.btn_export)
    probe("去问答", page.btn_chat)
    probe("链接…", page.btn_link)

    print("\n== 视频下载页（三种输入）==")
    app.open_crawl("download")
    app.update()
    cp = app._pages["crawl"]
    for key in ("link", "direct", "file"):
        cp.download_inputs.set(key, fire=True)
        app.update()
        print(f"输入方式 {key:6s} 标签={cp.link_entry._label.cget('text')!r}")
    cp.download_inputs.set("direct", fire=True)
    cp.link_entry.set("https://v3-web.douyinvod.com/aa/bb/video.mp4")
    cp.parse_link()
    app.update()
    print("直链识别 =", bool(cp._direct_url), "| 提示 =", cp.link_hint.cget("text")[:40])
    assert cp._direct_url.endswith("video.mp4")

    print("\n== 音频转写页 ==")
    app._select("transcribe")
    app.update()
    tp = app.transcribe_page
    probe("来源分段", tp.seg_kind)
    probe("输入框", tp.input_text)
    probe("模型下拉", tp.model_box)
    probe("开始按钮", tp.btn_start)
    probe("下载模型", tp.btn_fetch)
    probe("进度条", tp.progress)
    probe("日志", tp.log_view)
    probe("结果树", tp.tree)
    probe("原文框", tp.body_text)
    print("模型选项 =", tp.model_box.cget("values"))
    print("当前模型 =", tp.model_key(), "音源 =", tp.source_key())

    # 打开目录必须指向转写内容，不是空的 data/audio
    import gui.pages.transcribe_page as tp_mod

    opened = {}
    tp_mod.os.startfile = lambda target: opened.setdefault("path", Path(target))
    tp._open_dir()
    print("打开目录 =", opened.get("path"))
    assert opened["path"].name == "音频转写", opened
    assert opened["path"].is_dir()

    print("\n== 问答页 ==")
    app._select("chat")
    app.update()
    cp = app.chat_page
    probe("供应商下拉", cp.provider_box)
    probe("模型下拉", cp.model_box)
    probe("范围分段", cp.seg_scope)
    probe("对话区", cp.chat_text)
    probe("引用列表", cp.cite_list)
    probe("提问框", cp.question)
    probe("发送", cp.btn_send)
    print("供应商 =", cp.provider_box.cget("values"))
    print("范围说明 =", cp.scope_label.cget("text"))

    print("\n== 来源目录 ==")
    from pathlib import Path as _Path

    from services.blogger.job import CrawlOutcome

    page.outcome = CrawlOutcome(
        ok=True, keyword="电商agent", export_path=_Path("data/exports/搜索_电商agent/x.csv")
    )
    root = page.origin_root()
    print("搜索来源 =", root)
    assert root is not None and root.name == "搜索_电商agent"

    page.outcome = CrawlOutcome(ok=True, export_path=_Path("data/exports/宁夏博物馆/x.csv"))
    root = page.origin_root()
    print("博主来源 =", root)
    assert root is not None and root.name == "宁夏博物馆"
    page.outcome = None

    print("\n== 设置环 ==")
    app.stop_event.set()
    app.destroy()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
