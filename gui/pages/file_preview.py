"""文件导入预览：先看清楚文件里有什么，再挑要处理的行和"链接列"。

以前选完文件就直接开始抓：用户既不知道读到了几行，也不知道程序认的是哪一列，
遇到"文件里有表头 / 链接在第 4 列 / 只有一半行是视频"就只能靠猜。这个弹窗把
三件事一次讲清楚：

1. 表格原样铺开（最多 1000 行）；
2. 「链接列」可以手动换，换完立刻重算每行能不能认出 ID；
3. 勾选要处理的行（默认全选），确定后只把勾中的交给上层。
"""

from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import ttk
from typing import List, Optional

from core.table_file import MAX_PREVIEW_ROWS, extract_ids, guess_link_column, read_table
from gui.theme import (
    AMBER,
    BG,
    BORDER,
    CARD,
    CARD_ALT,
    FONT_BODY,
    FONT_H2,
    FONT_SMALL,
    FONT_TINY,
    GREEN,
    RED,
    TEXT,
    TEXT_DIM,
    TEXT_MUTED,
)
from gui.widgets import FlatButton, RoundedCard, sc

ALL_TEXT = "整行文本（在每行里找）"
MAX_COLUMNS = 6


@dataclass
class FileSelection:
    ids: List[str] = field(default_factory=list)
    path: Path | None = None
    rows_total: int = 0
    rows_selected: int = 0
    column_name: str = ""


def build_selection(
    headers: List[str], rows: List[List[str]], column: int, selected: List[int]
) -> FileSelection:
    ids = extract_ids(rows, column, selected)
    return FileSelection(
        ids=ids,
        rows_total=len(rows),
        rows_selected=len(selected),
        column_name=ALL_TEXT if column < 0 else headers[column],
    )


class PreviewDialog(tk.Toplevel):
    def __init__(self, parent, path: Path) -> None:
        super().__init__(parent)
        self.withdraw()
        self.title("导入预览")
        self.configure(bg=BG)
        self.transient(parent)
        self.result: Optional[FileSelection] = None
        self.path = Path(path)
        self.headers, self.rows = read_table(self.path)
        self.truncated = len(self.rows) > MAX_PREVIEW_ROWS
        self.rows = self.rows[:MAX_PREVIEW_ROWS]
        self.selected = set(range(len(self.rows)))
        self.column = guess_link_column(self.headers, self.rows)

        self._build()
        self._refresh()

        self.update_idletasks()
        width, height = sc(880), sc(560)
        x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
        self.geometry(f"{width}x{height}+{max(x, 0)}+{max(y, 0)}")
        self.deiconify()
        self.grab_set()
        self.bind("<Escape>", lambda _e: self._cancel())
        self.protocol("WM_DELETE_WINDOW", self._cancel)

    # ------------------------------------------------------------------ 布局
    def _build(self) -> None:
        top = RoundedCard(self, padding=sc(14))
        top.pack(fill="x", padx=sc(16), pady=(sc(14), sc(8)))
        body = top.body

        tk.Label(
            body, text=self.path.name, bg=CARD, fg=TEXT, font=FONT_H2, anchor="w",
        ).pack(fill="x")
        info = f"共 {len(self.rows):,} 行" + (
            f"（预览前 {MAX_PREVIEW_ROWS} 行）" if self.truncated else ""
        )
        tk.Label(body, text=info, bg=CARD, fg=TEXT_MUTED, font=FONT_TINY, anchor="w").pack(
            fill="x", pady=(sc(2), sc(10))
        )

        row = tk.Frame(body, bg=CARD)
        row.pack(fill="x")
        tk.Label(row, text="哪一列是视频链接", bg=CARD, fg=TEXT_DIM, font=FONT_SMALL).pack(
            side="left"
        )
        self.column_var = tk.StringVar()
        options = list(self.headers) + [ALL_TEXT]
        self.column_box = ttk.Combobox(
            row, textvariable=self.column_var, values=options, state="readonly",
            width=28, font=FONT_SMALL, style="Dark.TCombobox",
        )
        self.column_box.current(min(self.column, len(self.headers) - 1))
        self.column_box.pack(side="left", padx=(sc(8), sc(12)))
        self.column_box.bind("<<ComboboxSelected>>", lambda _e: self._on_column_change())

        FlatButton(row, "全选", self._select_all, variant="ghost", width=62, height=28,
                   font=FONT_TINY, bg=CARD).pack(side="left")
        FlatButton(row, "全不选", self._select_none, variant="ghost", width=72, height=28,
                   font=FONT_TINY, bg=CARD).pack(side="left", padx=(sc(6), 0))
        self.count_label = tk.Label(
            row, text="", bg=CARD, fg=TEXT_MUTED, font=FONT_TINY,
        )
        self.count_label.pack(side="right")

        wrap = tk.Frame(self, bg=BG)
        wrap.pack(fill="both", expand=True, padx=sc(16))
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)

        preview = self.headers[:MAX_COLUMNS]
        columns = ("sel", "id") + tuple(f"c{i}" for i in range(len(preview)))
        self.tree = ttk.Treeview(wrap, columns=columns, show="headings",
                                 style="Dark.Treeview")
        self.tree.heading("sel", text="选")
        self.tree.heading("id", text="认出的作品 ID")
        self.tree.column("sel", width=sc(38), anchor="center", stretch=False)
        self.tree.column("id", width=sc(150), anchor="w", stretch=False)
        for i, name in enumerate(preview):
            self.tree.heading(f"c{i}", text=name[:14])
            self.tree.column(f"c{i}", width=sc(120), anchor="w")
        self.tree.grid(row=0, column=0, sticky="nsew")
        yscroll = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview,
                                style="Dark.Vertical.TScrollbar")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll = ttk.Scrollbar(wrap, orient="horizontal", command=self.tree.xview,
                                style="Dark.Horizontal.TScrollbar")
        xscroll.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.tree.bind("<Button-1>", self._on_click)
        self.tree.bind("<space>", self._on_space)

        footer = tk.Frame(self, bg=BG)
        footer.pack(fill="x", padx=sc(16), pady=sc(12))
        self.hint = tk.Label(
            footer, text="", bg=BG, fg=TEXT_MUTED, font=FONT_TINY, anchor="w",
            justify="left",
        )
        self.hint.pack(side="left", fill="x", expand=True)
        FlatButton(footer, "取消", self._cancel, variant="ghost", width=84, height=36,
                   bg=BG).pack(side="right")
        FlatButton(footer, "用选中的行", self._confirm, variant="primary", width=120,
                   height=36, bg=BG).pack(side="right", padx=(0, sc(8)))

    # ------------------------------------------------------------------ 数据
    def _current_column(self) -> int:
        choice = self.column_var.get()
        if choice == ALL_TEXT:
            return -1
        return self.headers.index(choice)

    def _refresh(self) -> None:
        column = self._current_column()
        for item in self.tree.get_children():
            self.tree.delete(item)
        preview = self.headers[:MAX_COLUMNS]
        bad = 0
        for index, row in enumerate(self.rows):
            ids = extract_ids(self.rows, column, [index])
            if not ids:
                bad += 1
            values = [
                "☑" if index in self.selected else "☐",
                ids[0] if ids else "✗ 没认出",
            ]
            values += [cell[:40] for cell in row[: len(preview)]]
            values += [""] * (len(preview) - (len(row[: len(preview)])))
            self.tree.insert("", "end", iid=str(index), values=values)
        count = len(self.selected)
        self.count_label.configure(
            text=f"已选 {count} / {len(self.rows)} 行", fg=TEXT if count else AMBER
        )
        if bad:
            self.hint.configure(
                text=f"有 {bad} 行在「{self.column_var.get()}」里找不到作品 ID（显示 ✗），"
                     "换一列试试；勾中的行里认不出的会自动跳过。",
                fg=AMBER,
            )
        else:
            self.hint.configure(
                text="全部行都能认出作品 ID，勾选后点「用选中的行」。", fg=GREEN
            )

    def _on_column_change(self) -> None:
        self.column = self._current_column()
        self._refresh()

    def _on_click(self, event):
        if self.tree.identify_column(event.x) != "#1":
            return None
        item = self.tree.identify_row(event.y)
        if not item:
            return None
        index = int(item)
        if index in self.selected:
            self.selected.discard(index)
        else:
            self.selected.add(index)
        self.tree.set(item, "sel", "☑" if index in self.selected else "☐")
        count = len(self.selected)
        self.count_label.configure(
            text=f"已选 {count} / {len(self.rows)} 行", fg=TEXT if count else AMBER
        )
        return "break"

    def _on_space(self, _event=None):
        for item in self.tree.selection():
            index = int(item)
            if index in self.selected:
                self.selected.discard(index)
            else:
                self.selected.add(index)
            self.tree.set(item, "sel", "☑" if index in self.selected else "☐")
        self._refresh_count()
        return "break"

    def _refresh_count(self) -> None:
        count = len(self.selected)
        self.count_label.configure(
            text=f"已选 {count} / {len(self.rows)} 行", fg=TEXT if count else AMBER
        )

    def _select_all(self) -> None:
        self.selected = set(range(len(self.rows)))
        self._refresh()

    def _select_none(self) -> None:
        self.selected = set()
        self._refresh()

    # ------------------------------------------------------------------ 结束
    def _confirm(self) -> None:
        if not self.selected:
            self.hint.configure(text="一行都没选。", fg=RED)
            return
        self.result = build_selection(
            self.headers, self.rows, self._current_column(), sorted(self.selected)
        )
        if not self.result.ids:
            self.hint.configure(
                text=f"选中的行在「{self.column_var.get()}」里都认不出 ID，换一列再试。",
                fg=RED,
            )
            self.result = None
            return
        self.grab_release()
        self.destroy()

    def _cancel(self) -> None:
        self.result = None
        self.grab_release()
        self.destroy()


def choose(parent, path: Path | str) -> Optional[FileSelection]:
    """弹出预览让用户挑；取消返回 None。"""
    dialog = PreviewDialog(parent, Path(path))
    parent.wait_window(dialog)
    return dialog.result
