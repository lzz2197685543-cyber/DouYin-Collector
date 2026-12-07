"""问答页的两个弹窗：改提示词、挑视频。

都做成模态：配置/挑选用完即走，不占导航位。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Dict, List, Optional

from gui import theme
from gui.theme import (
    BG,
    CARD,
    CARD_ALT,
    FONT_BODY,
    FONT_SMALL,
    FONT_TINY,
    RED,
    TEXT,
    TEXT_DIM,
    TEXT_MUTED,
)
from gui.widgets import FlatButton, RoundedCard, SectionTitle, Segmented, sc
from services.chat import prompts
from services.transcribe.store import TranscriptStore


class PromptDialog(tk.Toplevel):
    """编辑问答两份系统提示词 + 要点生成的用户提示词；留空 = 内置默认。"""

    def __init__(self, master, page) -> None:
        super().__init__(master)
        self.page = page
        self.transient(master.winfo_toplevel())
        self.title("提示词")
        self.configure(bg=BG)
        self.geometry(f"{sc(760)}x{sc(560)}")
        self.minsize(sc(640), sc(460))
        self.resizable(True, True)
        self.grab_set()

        current = prompts.custom()
        self._defaults: Dict[str, str] = {
            "material": prompts.DEFAULT_MATERIAL,
            "free": prompts.DEFAULT_FREE,
            "summary": prompts.DEFAULT_SUMMARY_USER,
        }
        self._texts: Dict[str, str] = {
            key: (current[key].strip() or default)
            for key, default in self._defaults.items()
        }
        self._edited = {key: False for key in self._defaults}
        self._tab = "material"

        card = RoundedCard(self, padding=sc(18))
        card.pack(fill="both", expand=True, padx=sc(16), pady=sc(16))
        body = card.body

        SectionTitle(body, "提示词").pack(fill="x")
        hint = tk.Label(
            body,
            text="材料问答 / 自由聊天只写规则（角色、语气、引用格式），材料自动附在问题后。"
                 "要点生成可用 {title} {author} {duration} {text} 占位符，不写 {text} 会自动附全文。"
                 "留空保存 = 恢复内置默认。",
            bg=CARD, fg=TEXT_MUTED, font=FONT_TINY, anchor="w", justify="left",
            wraplength=sc(680),
        )
        hint.pack(fill="x", pady=(sc(4), sc(8)))

        self.seg = Segmented(
            body, [("material", "材料问答"), ("free", "自由聊天"), ("summary", "要点生成")],
            bg=CARD, on_change=self._switch,
        )
        self.seg.pack(anchor="w", pady=(0, sc(8)))

        holder = tk.Frame(body, bg=CARD_ALT, highlightthickness=1,
                          highlightbackground=theme.BORDER)
        holder.pack(fill="both", expand=True)
        self.text = tk.Text(
            holder, bg=CARD_ALT, fg=TEXT, insertbackground=TEXT, bd=0,
            relief="flat", wrap="word", font=FONT_SMALL, padx=sc(10), pady=sc(8),
            height=12, highlightthickness=0, undo=True,
        )
        self.text.pack(fill="both", expand=True)
        self.text.insert("1.0", self._texts["material"])

        self.status = tk.Label(body, text="", bg=CARD, fg=TEXT_MUTED,
                               font=FONT_TINY, anchor="w", justify="left")
        self.status.pack(fill="x", pady=(sc(6), sc(4)))
        self._refresh_status()

        row = tk.Frame(body, bg=CARD)
        row.pack(fill="x", pady=(sc(6), 0))
        FlatButton(row, "恢复默认", self._restore, variant="ghost", width=96,
                   height=32, font=FONT_SMALL, bg=CARD).pack(side="left")
        FlatButton(row, "取消", self._cancel, variant="ghost", width=76,
                   height=32, font=FONT_SMALL, bg=CARD).pack(side="right")
        FlatButton(row, "保存", self._save, variant="primary", width=86,
                   height=32, font=FONT_SMALL, bg=CARD).pack(side="right", padx=(0, sc(8)))

        self.bind("<Escape>", lambda _e: self._cancel())
        self._center(master)

    # ------------------------------------------------------------------ 内部
    def _center(self, master) -> None:
        self.update_idletasks()
        top = master.winfo_toplevel()
        x = top.winfo_rootx() + (top.winfo_width() - self.winfo_width()) // 2
        y = top.winfo_rooty() + (top.winfo_height() - self.winfo_height()) // 2
        self.geometry(f"+{max(0, x)}+{max(0, y)}")

    def _stash(self) -> None:
        self._texts[self._tab] = self.text.get("1.0", "end-1c")
        self._edited[self._tab] = True

    def _switch(self, key: str) -> None:
        self._stash()
        self._tab = key
        self.text.delete("1.0", "end")
        self.text.insert("1.0", self._texts[key])
        self._refresh_status()

    def _refresh_status(self) -> None:
        current = self.text.get("1.0", "end-1c") if hasattr(self, "text") else ""
        default = self._defaults[self._tab]
        label = "自定义" if current.strip() and current.strip() != default.strip() else "内置默认"
        self.status.configure(text=f"当前：{label} · 字数 {len(current)}")

    def _restore(self) -> None:
        default = self._defaults[self._tab]
        self.text.delete("1.0", "end")
        self.text.insert("1.0", default)
        self._texts[self._tab] = default
        self._edited[self._tab] = False
        self._refresh_status()

    def _save(self) -> None:
        self._stash()
        values = {}
        for key, default in self._defaults.items():
            value = self._texts[key].strip()
            values[key] = "" if value == default.strip() else value
        try:
            prompts.save(values["material"], values["free"], values["summary"])
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("保存失败", f"{type(exc).__name__}: {exc}", parent=self)
            return
        self.destroy()

    def _cancel(self) -> None:
        self.destroy()


class VideoPickerDialog(tk.Toplevel):
    """从所有已转写视频里勾几条：问答只检索这几条。"""

    def __init__(self, master, selected: Optional[List[str]] = None,
                 store: Optional[TranscriptStore] = None) -> None:
        super().__init__(master)
        self._store = store
        self.transient(master.winfo_toplevel())
        self.title("选择要问的视频")
        self.configure(bg=BG)
        self.geometry(f"{sc(860)}x{sc(580)}")
        self.minsize(sc(700), sc(460))
        self.grab_set()

        self.result: Optional[List[str]] = None
        store = self._store or TranscriptStore()
        self._all = sorted(store.load_many(), key=lambda t: (t.title or t.aweme_id))
        self._checked = {str(item) for item in (selected or []) if item}
        self._shown: List[str] = []

        card = RoundedCard(self, padding=sc(16))
        card.pack(fill="both", expand=True, padx=sc(16), pady=sc(16))
        body = card.body

        head = tk.Frame(body, bg=CARD)
        head.pack(fill="x")
        SectionTitle(head, "已转写的视频").pack(side="left")
        self.count_label = tk.Label(head, text="", bg=CARD, fg=TEXT_MUTED, font=FONT_TINY)
        self.count_label.pack(side="left", padx=(sc(10), 0))
        FlatButton(head, "全不选", self._all_off, variant="ghost", width=76, height=28,
                   font=FONT_TINY, bg=CARD).pack(side="right")
        FlatButton(head, "全选", self._all_on, variant="ghost", width=66, height=28,
                   font=FONT_TINY, bg=CARD).pack(side="right", padx=(0, sc(6)))

        filter_row = tk.Frame(body, bg=CARD)
        filter_row.pack(fill="x", pady=(sc(8), sc(6)))
        tk.Label(filter_row, text="筛选", bg=CARD, fg=TEXT_DIM,
                 font=FONT_SMALL).pack(side="left")
        self.query = tk.StringVar()
        entry = tk.Entry(
            filter_row, textvariable=self.query, bg=CARD_ALT, fg=TEXT,
            insertbackground=TEXT, relief="flat", bd=0, font=FONT_SMALL,
        )
        entry.pack(side="left", fill="x", expand=True, padx=(sc(8), sc(8)), ipady=sc(5))
        self.query.trace_add("write", lambda *_a: self._refresh_rows())

        wrap = tk.Frame(body, bg=CARD)
        wrap.pack(fill="both", expand=True)
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            wrap, columns=("pick", "title", "author", "chars", "dur"),
            show="headings", style="Dark.Treeview", selectmode="browse",
        )
        for key, text, width, anchor in (
            ("pick", "选", 52, "center"),
            ("title", "标题", 400, "w"),
            ("author", "作者", 150, "w"),
            ("chars", "字数", 80, "e"),
            ("dur", "时长", 80, "e"),
        ):
            self.tree.heading(key, text=text)
            self.tree.column(key, width=sc(width), anchor=anchor,
                             stretch=(key == "title"))
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview,
                               style="Dark.Vertical.TScrollbar")
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<Button-1>", self._on_click)
        self.tree.bind("<Double-1>", self._on_click)

        self._refresh_rows()

        row = tk.Frame(body, bg=CARD)
        row.pack(fill="x", pady=(sc(8), 0))
        FlatButton(row, "取消", self._cancel, variant="ghost", width=76, height=32,
                   font=FONT_SMALL, bg=CARD).pack(side="right")
        FlatButton(row, "确定", self._ok, variant="primary", width=86, height=32,
                   font=FONT_SMALL, bg=CARD).pack(side="right", padx=(0, sc(8)))
        self.bind("<Escape>", lambda _e: self._cancel())
        self._center(master)

    def _center(self, master) -> None:
        self.update_idletasks()
        top = master.winfo_toplevel()
        x = top.winfo_rootx() + (top.winfo_width() - self.winfo_width()) // 2
        y = top.winfo_rooty() + (top.winfo_height() - self.winfo_height()) // 2
        self.geometry(f"+{max(0, x)}+{max(0, y)}")

    # ------------------------------------------------------------------ 列表
    def _refresh_rows(self) -> None:
        query = self.query.get().strip().lower()
        self.tree.delete(*self.tree.get_children())
        self._shown = []
        for item in self._all:
            haystack = f"{item.title} {item.author} {item.aweme_id}".lower()
            if query and query not in haystack:
                continue
            key = item.aweme_id
            self._shown.append(key)
            self.tree.insert(
                "", "end", iid=key,
                values=(
                    "☑" if key in self._checked else "☐",
                    item.title or item.aweme_id,
                    item.author,
                    f"{item.chars:,}",
                    f"{item.duration_s:.0f}s",
                ),
            )
        self._refresh_count()

    def _refresh_count(self) -> None:
        if not self._all:
            self.count_label.configure(text="还没有转写内容：先在结果页转写几条")
            return
        chars = sum(
            item.chars for item in self._all if item.aweme_id in self._checked
        )
        self.count_label.configure(text=f"已选 {len(self._checked)} 条 · {chars:,} 字")

    def _toggle(self, key: str) -> None:
        if key in self._checked:
            self._checked.discard(key)
            mark = "☐"
        else:
            self._checked.add(key)
            mark = "☑"
        if self.tree.exists(key):
            values = list(self.tree.item(key, "values"))
            values[0] = mark
            self.tree.item(key, values=values)
        self._refresh_count()

    def _on_click(self, event) -> None:
        row = self.tree.identify_row(event.y)
        if row:
            self._toggle(row)
            return "break"
        return None

    def _all_on(self) -> None:
        self._checked = {item.aweme_id for item in self._all}
        self._refresh_rows()

    def _all_off(self) -> None:
        self._checked.clear()
        self._refresh_rows()

    def _ok(self) -> None:
        self.result = [item.aweme_id for item in self._all if item.aweme_id in self._checked]
        self.destroy()

    def _cancel(self) -> None:
        self.result = None
        self.destroy()


def choose_videos(master, selected: Optional[List[str]] = None,
                  store: Optional[TranscriptStore] = None) -> Optional[List[str]]:
    dialog = VideoPickerDialog(master, selected, store=store)
    master.wait_window(dialog)
    return dialog.result


def edit_prompts(master, page) -> None:
    dialog = PromptDialog(master, page)
    master.wait_window(dialog)
