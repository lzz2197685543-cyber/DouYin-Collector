"""结果页：一次任务抓到的所有东西，分三个页签看。

为什么用页签而不是三张页面：作品、评论、评论人本来就是**同一次任务**的三个视角，
分成三个页面会让用户来回切菜单找数据。这里的页签只换表格，不换页面。

三个页签的列宽都是算过的：表格可视宽度约 900px（窗口 1200 减去侧栏和边距），
列宽总和必须小于它，否则最后几列会被裁掉 —— 这个坑踩过一次（"转发"列看不见）。
"""

from __future__ import annotations

import os
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any, Dict, List, Optional, Tuple

from gui.theme import (
    BG,
    CARD,
    CARD_ALT,
    FONT_BODY,
    FONT_H1,
    FONT_SMALL,
    FONT_TINY,
    RED,
    TEXT,
    TEXT_DIM,
    TEXT_MUTED,
)
from gui.widgets import (
    FlatButton,
    LabeledEntry,
    RoundedCard,
    Segmented,
    sc,
)
from services.blogger.job import CrawlOutcome
from services.comment.job import CommentOutcome

#: 每个页签的列定义：(字段, 表头, 像素宽, 对齐)
COLUMNS_POST = [
    # 第一列是勾选框：点它只切换选择，不触发打开视频
    ("sel", "", 30, "center"),
    ("idx", "#", 38, "center"),
    ("title", "标题", 300, "w"),
    # 转写状态紧挨着标题：默认视口里就能看见，不用横向滚动
    ("trans", "转写", 104, "center"),
    ("pub", "发布时间", 132, "w"),
    ("dur", "时长", 62, "e"),
    ("digg", "点赞", 66, "e"),
    ("comment", "评论", 62, "e"),
    ("collect", "收藏", 62, "e"),
    ("share", "转发", 62, "e"),
    ("ori", "类型", 62, "center"),
]

COLUMNS_COMMENT = [
    ("idx", "#", 38, "center"),
    ("text", "评论内容", 340, "w"),
    ("digg", "点赞", 62, "e"),
    ("reply", "回复", 62, "e"),
    ("ip", "IP属地", 76, "center"),
    ("time", "时间", 128, "w"),
    ("user", "评论人", 176, "w"),
]

COLUMNS_COMMENTER = [
    ("idx", "#", 38, "center"),
    ("name", "评论人", 180, "w"),
    ("unique", "抖音号", 140, "w"),
    ("fans", "粉丝", 76, "e"),
    ("works", "作品数", 76, "e"),
    ("count", "评论条数", 78, "e"),
    ("digg", "这些评论获赞", 100, "e"),
    ("ip", "IP属地", 84, "center"),
]

TABS = [
    ("post", "作品"),
    ("comment", "评论"),
    ("commenter", "评论人"),
]

TAB_COLUMNS = {"post": COLUMNS_POST, "comment": COLUMNS_COMMENT, "commenter": COLUMNS_COMMENTER}

TAB_HINT = {
    "post": "点最左边的框勾选 · 双击一行打开对应的抖音视频页",
    "comment": "双击一行可以打开这条评论所在的视频",
    "commenter": "双击一行可以打开该评论人的主页",
}

EMPTY_TEXT = {
    "post": "还没有作品数据\n在左侧设置目标并开始任务",
    "comment": "还没有评论数据\n在左侧切到「评论」，或从作品结果继续抓评论",
    "commenter": "还没有评论人数据\n勾上「评论人信息」才会补粉丝数等资料",
}


class ResultPage(tk.Frame):
    def __init__(self, master, app, embedded: bool = False) -> None:
        super().__init__(master, bg=BG)
        self.app = app
        self.embedded = embedded
        self.outcome: Optional[CrawlOutcome] = None
        self.comment_outcome: Optional[CommentOutcome] = None
        self.tab = "post"
        self.context = "blogger"
        #: 勾选了哪几条（aweme_id）；转写、问答都从这里拿目标
        self.selected: set[str] = set()
        #: aweme_id -> {"chars": int, "status": str, "summary": bool}
        self.trans_meta: Dict[str, Dict[str, Any]] = {}
        self._states: Dict[str, Dict[str, Any]] = {
            "blogger": {"outcome": None, "comments": None, "tab": "post"},
            "search": {"outcome": None, "comments": None, "tab": "post"},
            "comment": {"outcome": None, "comments": None, "tab": "comment"},
        }
        self._rows: Dict[str, List[Tuple[Any, ...]]] = {"post": [], "comment": [], "commenter": []}
        self._keys: Dict[str, List[str]] = {"post": [], "comment": [], "commenter": []}

        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        # ---------------- 概览 ----------------
        card = RoundedCard(self, padding=14 if embedded else 16)
        card.grid(row=0, column=0, sticky="ew")
        head = tk.Frame(card.body, bg=CARD)
        head.pack(fill="x")

        left = tk.Frame(head, bg=CARD)
        left.pack(side="left", fill="x", expand=True)

        self.name_label = tk.Label(
            left, text="还没有数据", bg=CARD, fg=TEXT,
            font=FONT_H1, anchor="w",
        )
        self.name_label.pack(anchor="w")

        buttons = tk.Frame(card.body if embedded else head, bg=CARD)
        if embedded:
            buttons.pack(fill="x", pady=(sc(10), 0))
        else:
            buttons.pack(side="right")

        # 只留「打开目录」：表格在任务结束时就自动导出了，再放一个「导出」按钮
        # 只会让人以为"不点就没导出"；评论也在左侧勾选项里触发，这里不用重复入口。
        self.open_dir_button = FlatButton(
            buttons, "打开目录", self.open_folder, variant="ghost",
            width=82, height=32, bg=CARD, font=FONT_SMALL,
        )
        self.open_dir_button.pack(side="left")

        # 统计单独一行 + 折行：它可能很长（作品/页数/评论/评论人…），
        # 和按钮挤一行会把按钮挤出卡片外（右侧"再导出"被裁掉过）。
        self.meta_label = tk.Label(
            card.body, text="抓一次之后这里会显示博主信息和统计", bg=CARD,
            fg=TEXT_MUTED, font=FONT_SMALL, anchor="w", justify="left",
            wraplength=sc(720 if embedded else 1050),
        )
        self.meta_label.pack(fill="x", pady=(sc(6), 0))

        # ---------------- 页签 + 过滤 ----------------
        bar = tk.Frame(self, bg=BG)
        bar.grid(row=1, column=0, sticky="ew", pady=(sc(12), sc(8)))

        self.tab_switch = Segmented(bar, TABS, bg=BG, on_change=self._on_tab_change)
        self.tab_switch.pack(side="left")

        self.count_label = tk.Label(bar, text="", bg=BG, fg=TEXT_MUTED, font=FONT_TINY)
        self.count_label.pack(side="right", padx=(sc(10), 0))

        self.search_entry = LabeledEntry(
            bar, "", placeholder="按内容过滤…", bg=BG, width=220,
        )
        self.search_entry.var.trace_add("write", lambda *_: self.apply_filter())
        self.search_entry.pack(side="right", padx=(sc(24), 0))

        # ---------------- 表格 ----------------
        table_card = RoundedCard(self, padding=0)
        table_card.grid(row=2, column=0, sticky="nsew")
        tbody = table_card.body

        self.footer = tk.Label(
            tbody, text=TAB_HINT["post"], bg=CARD, fg=TEXT_MUTED, font=FONT_TINY, anchor="w",
        )
        # 先 pack 底部提示，再 pack 表格：pack 按顺序分配空间，先来的表格会把
        # 后面的控件挤没，最后一行数据直接盖在提示文字上。
        self.footer.pack(side="bottom", fill="x", padx=sc(16), pady=(0, sc(10)))

        # 转写工具条：夹在表格和底部提示之间
        self.toolbar = tk.Frame(tbody, bg=CARD)
        self.toolbar.pack(side="bottom", fill="x", padx=sc(16), pady=(0, sc(6)))

        self.sel_label = tk.Label(
            self.toolbar, text="未选", bg=CARD, fg=TEXT_MUTED, font=FONT_TINY,
        )
        self.sel_label.pack(side="left")

        self.btn_chat = FlatButton(
            self.toolbar, "去问答", self._goto_chat, variant="ghost",
            width=88, height=30, font=FONT_SMALL, bg=CARD,
        )
        self.btn_chat.pack(side="right", padx=(sc(6), 0))
        self.btn_link = FlatButton(
            self.toolbar, "链接…", self._link_menu, variant="ghost",
            width=76, height=30, font=FONT_SMALL, bg=CARD,
        )
        self.btn_link.pack(side="right", padx=(sc(6), 0))
        self.btn_export = FlatButton(
            self.toolbar, "导出转写", self._export_transcripts, variant="ghost",
            width=98, height=30, font=FONT_SMALL, bg=CARD,
        )
        self.btn_export.pack(side="right", padx=(sc(6), 0))
        self.btn_summary = FlatButton(
            self.toolbar, "生成要点", self._summarize_selected, variant="ghost",
            width=98, height=30, font=FONT_SMALL, bg=CARD,
        )
        self.btn_summary.pack(side="right", padx=(sc(6), 0))
        self.btn_trans_all = FlatButton(
            self.toolbar, "转写全部", self._transcribe_all, variant="ghost",
            width=98, height=30, font=FONT_SMALL, bg=CARD,
        )
        self.btn_trans_all.pack(side="right", padx=(sc(6), 0))
        self.btn_trans_sel = FlatButton(
            self.toolbar, "转写选中", self._transcribe_selected, variant="primary",
            width=104, height=30, font=FONT_SMALL, bg=CARD,
        )
        self.btn_trans_sel.pack(side="right")

        wrapper = tk.Frame(tbody, bg=CARD)
        wrapper.pack(fill="both", expand=True, padx=sc(12), pady=sc(12))

        self.tree = ttk.Treeview(
            wrapper, columns=[c[0] for c in COLUMNS_POST], show="headings",
            style="Dark.Treeview", selectmode="browse",
        )
        for key, title, width, anchor in COLUMNS_POST:
            self.tree.heading(key, text=title, anchor=anchor)
            # stretch=False 很关键：让 ttk 去"压缩列宽以适应窗口"的话，列宽合计永远
            # 等于表格宽度，xview 永远是 (0,1)，横向滚动条就是个摆设（用户反馈过）。
            # 固定列宽后内容超出才会真的横向滚动。
            self.tree.column(key, width=sc(width), minwidth=sc(min(width, 120)),
                             anchor=anchor, stretch=False)
        self.scroll = ttk.Scrollbar(
            wrapper, orient="vertical", command=self.tree.yview,
            style="Dark.Vertical.TScrollbar",
        )
        self.scroll.pack(side="right", fill="y", padx=(sc(6), 0))

        self.hscroll = ttk.Scrollbar(
            wrapper, orient="horizontal", command=self.tree.xview,
            style="Dark.Horizontal.TScrollbar",
        )
        self.hscroll.pack(side="bottom", fill="x", pady=(sc(6), 0))
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.configure(yscrollcommand=self.scroll.set, xscrollcommand=self.hscroll.set)
        # 横向滚动条交给 ttk 自己处理：之前手写过一套拖动逻辑，
        # 结果 Button-1 被 return "break" 吃掉，在 Windows 主题下反而拖不动（踩过）。
        self.tree.bind("<Shift-MouseWheel>", self._on_horizontal_wheel)
        # 显式绑滚轮：ttk 自带的绑定要看焦点，鼠标在表上但焦点在别处时就不滚
        self.tree.bind("<MouseWheel>", self._on_wheel)
        self.tree.bind("<Configure>", self._fit_columns, add="+")

        self.tree.tag_configure("odd", background=CARD)
        self.tree.tag_configure("even", background=CARD_ALT)
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<Button-3>", self._on_right_click)
        # 勾选列只切选择，不打开视频（双击那一列也一样）
        self.tree.bind("<Button-1>", self._on_tree_click, add="+")

        self.empty_label = tk.Label(
            tbody, text=EMPTY_TEXT["post"],
            bg=CARD, fg=TEXT_MUTED, font=FONT_BODY, justify="center",
        )
        self.empty_label.place(relx=0.5, rely=0.5, anchor="center")

        self._apply_columns("post")
        self._refresh()

    # ------------------------------------------------------------------ 数据

    def set_outcome(self, outcome: CrawlOutcome) -> None:
        # 换了结果集：之前的勾选和转写状态都不再对应，清掉避免误操作
        self.selected.clear()
        self.trans_meta.clear()
        # 结果归它自己的视图：带关键词的是搜索，否则是博主作品。
        # 不按"当前页面"存，否则博主的数据会出现在搜索视图里（踩过）。
        ctx = "search" if outcome.keyword else "blogger"
        self._states[ctx]["outcome"] = outcome
        if ctx != self.context:
            return
        self.outcome = outcome
        self._rebuild_rows()
        if self.tab == "post":
            self._apply_columns("post")
        self._refresh()
        self._update_summary()

    def set_comments(self, outcome: CommentOutcome) -> None:
        # 同上：评论跟着"来源"走（博主 / 搜索 / 单条视频），不跟着当前页面走
        origin = getattr(outcome, "origin", "") or "video"
        ctx = "comment" if origin == "video" else origin
        if ctx not in self._states:
            ctx = self.context
        self._states[ctx]["comments"] = outcome
        if ctx != self.context:
            return
        self.comment_outcome = outcome
        self._rebuild_rows()
        self._refresh()
        self._update_summary()

    def show_tab(self, key: str) -> None:
        if key not in TAB_COLUMNS:
            return
        self.tab = key
        self._states[self.context]["tab"] = key
        self.tab_switch.set(key)
        self._apply_columns(key)
        self._refresh()

    def _on_tab_change(self, key: str) -> None:
        self.tab = key
        self._states[self.context]["tab"] = key
        self._apply_columns(key)
        self._refresh()

    def switch_context(self, key: str) -> None:
        """切换任务视图，各模式保留自己的结果，不把搜索数据带到博主页。"""
        if key not in self._states or key == self.context:
            return
        current = self._states[self.context]
        current.update(
            outcome=self.outcome,
            comments=self.comment_outcome,
            tab=self.tab,
        )

        self.context = key
        state = self._states[key]
        self.outcome = state["outcome"]
        self.comment_outcome = state["comments"]
        self.tab = state["tab"]
        self.tab_switch.set(self.tab)
        self._rebuild_rows()
        self._apply_columns(self.tab)
        self._refresh()
        self._update_summary()

    def _rebuild_rows(self) -> None:
        post_rows: List[Tuple[Any, ...]] = []
        post_keys: List[str] = []
        if self.outcome is not None:
            for index, item in enumerate(self.outcome.videos, start=1):
                meta = self.trans_meta.get(item.aweme_id) or {}
                post_rows.append((
                    "☑" if item.aweme_id in self.selected else "☐",
                    index,
                    (item.desc or "（无标题）")[:52],
                    meta.get("status", ""),
                    item.published_at,
                    item.duration_text,
                    item.digg_count,
                    item.comment_count,
                    item.collect_count,
                    item.share_count,
                    item.orientation,
                ))
                post_keys.append(item.aweme_id)
        self._rows["post"] = post_rows
        self._keys["post"] = post_keys

        comment_rows: List[Tuple[Any, ...]] = []
        comment_keys: List[str] = []
        commenters_rows: List[Tuple[Any, ...]] = []
        commenter_keys: List[str] = []
        if self.comment_outcome is not None:
            for index, item in enumerate(self.comment_outcome.comments, start=1):
                comment_rows.append((
                    index,
                    (item.text or "（空）").replace("\n", " ")[:80],
                    item.digg_count,
                    item.reply_total,
                    item.ip_label,
                    item.published_at,
                    item.user_nickname,
                ))
                comment_keys.append(item.aweme_id)
            for index, person in enumerate(self.comment_outcome.commenters, start=1):
                commenters_rows.append((
                    index,
                    person.nickname,
                    person.unique_id,
                    person.follower_count if person.enriched else "",
                    person.aweme_count if person.enriched else "",
                    person.comment_count,
                    person.digg_total,
                    person.ip_label,
                ))
                commenter_keys.append(person.home_url)
        self._rows["comment"] = comment_rows
        self._keys["comment"] = comment_keys
        self._rows["commenter"] = commenters_rows
        self._keys["commenter"] = commenter_keys

    # ------------------------------------------------------------------ 渲染

    def _apply_columns(self, key: str) -> None:
        columns = TAB_COLUMNS[key]
        ids = [c[0] for c in columns]
        self.tree.configure(columns=ids, displaycolumns=ids)
        self._base_widths = {}
        for field, title, width, anchor in columns:
            self.tree.heading(field, text=title, anchor=anchor)
            # 固定列宽 + stretch=False：交给 ttk 自适应的话，列宽合计永远等于表格宽，
            # 横向滚动条就成了摆设（用户反馈"滚不动"就是这个原因）。
            self.tree.column(field, width=sc(width), anchor=anchor,
                             minwidth=sc(min(width, 120)), stretch=False)
            self._base_widths[field] = sc(width)
        self.footer.configure(text=TAB_HINT[key])
        self.empty_label.configure(text=EMPTY_TEXT[key])

    def _fit_columns(self, _event=None) -> None:
        """窗口变宽时把富余空间给标题列，变窄时还回去（否则右边一块空白）。

        注意只改"标题"这一列的宽度：它是唯一允许变宽的列，其余列固定，
        这样内容确实超出时才需要横向滚动，滚动条才有意义。
        """
        widths = getattr(self, "_base_widths", None)
        if not widths or "title" not in widths:
            return
        view = self.tree.winfo_width()
        if view <= 1:
            return
        target = widths["title"] + max(0, view - sum(widths.values()))
        if abs(int(self.tree.column("title", "width")) - target) > 2:
            self.tree.column("title", width=target)

    def _refresh(self) -> None:
        keyword = self.search_entry.get().strip().lower()
        rows = self._rows.get(self.tab, [])
        keys = self._keys.get(self.tab, [])

        selected = [] if keyword else list(zip(rows, keys))
        if keyword:
            selected = [(row, key) for row, key in zip(rows, keys)
                        if keyword in " ".join(str(cell) for cell in row).lower()]

        self.tree.delete(*self.tree.get_children())
        for index, (row, key) in enumerate(selected):
            self.tree.insert(
                "", "end", iid=str(index), values=row,
                tags=("even" if index % 2 else "odd",),
            )

        total = len(rows)
        self.count_label.configure(
            text=f"{len(selected)} / {total} 条" if keyword else f"{total} 条"
        )
        if selected:
            self.empty_label.place_forget()
        else:
            self.empty_label.place(relx=0.5, rely=0.5, anchor="center")

        # 把当前显示的 key 记下来，双击时按行号取
        self._visible_keys = [key for _row, key in selected]
        if self.tab == "post":
            self._sync_toolbar()

    def _update_summary(self) -> None:
        outcome = self.outcome
        cout = self.comment_outcome

        if outcome is not None and outcome.keyword:
            # 搜索来的结果：没有博主资料，标题就写关键词
            self.name_label.configure(text=f"搜索「{outcome.keyword}」")
            bits = []
            if outcome.videos:
                bits.append(f"视频 {len(outcome.videos)} 条")
            if outcome.pages:
                bits.append(f"{outcome.pages} 页")
            if outcome.elapsed_s:
                bits.append(f"{outcome.elapsed_s} 秒")
            if getattr(outcome, 'note', ''):
                # 筛选情况一定要写出来：不然用户不知道这 9 条是筛过的
                bits.append(outcome.note)
        elif outcome is not None and outcome.profile is not None:
            profile = outcome.profile
            self.name_label.configure(text=profile.nickname or "抖音博主")
            bits = []
            if profile.unique_id:
                bits.append(f"抖音号 {profile.unique_id}")
            if profile.follower_count:
                bits.append(f"粉丝 {profile.follower_count:,}")
            if outcome.videos:
                bits.append(f"作品 {len(outcome.videos)} 条")
            if outcome.pages:
                bits.append(f"{outcome.pages} 页")
            if outcome.elapsed_s:
                bits.append(f"{outcome.elapsed_s} 秒")
        elif cout is not None:
            self.name_label.configure(text="评论结果")
            bits = []
            if cout.videos_done:
                bits.append(f"{cout.videos_done} 条视频")
            if cout.comments:
                bits.append(f"评论 {len(cout.comments)} 条")
            if cout.commenters:
                bits.append(f"评论人 {len(cout.commenters)} 个")
            folders = {item.aweme_id for item in cout.comments}
            if len(folders) > 1:
                # 评论是按作品 ID 一个文件夹导出的，摊在多个目录里
                bits.append(f"{len(folders)} 个作品文件夹")
            if cout.elapsed_s:
                bits.append(f"{cout.elapsed_s} 秒")
        else:
            self.name_label.configure(text="还没有数据")
            self.meta_label.configure(text="抓一次之后这里会显示博主信息和统计")
            return

        if cout is not None and outcome is not None:
            if cout.comments:
                bits.append(f"评论 {len(cout.comments)} 条")
            if cout.commenters:
                bits.append(f"评论人 {len(cout.commenters)} 个")

        self.meta_label.configure(text="   ·   ".join(bits))

        # 页签上带数量，一眼能看出哪一页有数据
        counts = {"post": len(self._rows["post"]), "comment": len(self._rows["comment"]),
                  "commenter": len(self._rows["commenter"])}
        for key, label in TABS:
            self.tab_switch.set_label(key, f"{label} {counts[key]}" if counts[key] else label)

    # ------------------------------------------------------------------ 动作

    def _on_wheel(self, event):
        """鼠标滚轮滚表格（不管焦点在哪，只要指针在表上就滚）。"""
        step = -3 if event.delta > 0 else 3
        self.tree.yview_scroll(step, "units")
        return "break"

    def _on_horizontal_wheel(self, event):
        direction = -1 if event.delta > 0 else 1
        self.tree.xview_scroll(direction * 3, "units")
        return "break"

    # ------------------------------------------------------------------ 勾选 / 转写

    def selected_ids(self) -> List[str]:
        """按作品顺序返回勾选的 aweme_id（顺序稳定，批量任务才好报进度）。"""
        if self.outcome is None:
            return []
        return [item.aweme_id for item in self.outcome.videos if item.aweme_id in self.selected]

    def all_ids(self) -> List[str]:
        if self.outcome is None:
            return []
        return [item.aweme_id for item in self.outcome.videos]

    def _on_tree_click(self, event):
        """点第一列 = 勾选/取消。返回 "break" 免得再触发双击打开。"""
        if self.tree.identify_column(event.x) != "#1":
            return None
        row = self.tree.identify_row(event.y)
        if not row:
            return None
        position = int(row) if row.isdigit() else -1
        keys = getattr(self, "_visible_keys", [])
        if position < 0 or position >= len(keys):
            return None
        aweme_id = keys[position]
        if aweme_id in self.selected:
            self.selected.discard(aweme_id)
        else:
            self.selected.add(aweme_id)
        self.tree.set(row, "sel", "☑" if aweme_id in self.selected else "☐")
        self._sync_toolbar()
        return "break"

    def _sync_toolbar(self) -> None:
        if self.tab != "post":
            return
        count = len(self.selected)
        total = len(self.all_ids())
        self.sel_label.configure(
            text=f"已选 {count} 条" if count else f"共 {total} 条"
        )

    def set_trans_meta(self, aweme_id: str, *, chars: int = 0,
                       status: str = "", summary: bool = False) -> None:
        """转写完成后回填这一行的状态列（不整表重建，避免滚动位置丢失）。"""
        self.trans_meta[aweme_id] = {"chars": chars, "status": status, "summary": summary}
        if self.tab != "post":
            return
        keys = getattr(self, "_visible_keys", [])
        if aweme_id not in keys:
            return
        try:
            self.tree.set(str(keys.index(aweme_id)), "trans", status)
        except tk.TclError:
            pass

    def _require_selection(self, action: str):
        ids = self.selected_ids()
        if not ids:
            messagebox.showinfo("还没选", f"先在表格最左边勾几条，再点「{action}」。")
            return None
        return ids

    def origin_root(self):
        """这批内容属于谁：博主目录 / 搜索目录。导出、转写、音频都往这里放。"""
        outcome = self.outcome
        if outcome is None:
            return None
        path = getattr(outcome, "export_path", None)
        if path:
            return Path(path).parent
        keyword = getattr(outcome, "keyword", "") or ""
        if keyword:
            from services.blogger.table_store import safe_name
            from utils.paths import EXPORT_DIR

            return EXPORT_DIR / f"搜索_{safe_name(keyword)}"
        profile = getattr(outcome, "profile", None)
        if profile is not None and getattr(profile, "nickname", ""):
            from services.blogger.table_store import safe_name
            from utils.paths import EXPORT_DIR

            return EXPORT_DIR / safe_name(profile.nickname)
        return None

    def _transcribe_selected(self) -> None:
        ids = self._require_selection("转写选中")
        if ids:
            self.app.start_transcribe(ids, out_root=self.origin_root())

    def _transcribe_all(self) -> None:
        ids = self.all_ids()
        if not ids:
            messagebox.showinfo("没有数据", "先抓一次作品或搜索，再来转写。")
            return
        if len(ids) > 5 and not messagebox.askyesno(
            "转写全部",
            f"要对 {len(ids)} 条视频转写吗？\n本地模型每条几秒到一分钟，可以随时停止。",
        ):
            return
        self.app.start_transcribe(ids, out_root=self.origin_root())

    def _summarize_selected(self) -> None:
        ids = self.selected_ids() or [
            aweme_id for aweme_id, meta in self.trans_meta.items() if meta.get("chars")
        ]
        if not ids:
            messagebox.showinfo("没有转写", "先转写几条，再生成要点。")
            return
        self.app.start_summarize(ids)

    def _export_transcripts(self) -> None:
        self.app.export_transcripts(
            self.selected_ids() or self.all_ids(), out_root=self.origin_root()
        )

    # ------------------------------------------------------------------ 复制链接
    def _link_targets(self):
        """要复制哪几条：勾了就用勾的，没勾就用当前行/第一行。"""
        ids = self.selected_ids()
        if not ids:
            selection = self.tree.selection()
            keys = getattr(self, "_visible_keys", [])
            if selection and int(selection[0]) < len(keys):
                key = keys[int(selection[0])]
                ids = [key] if key and key.isdigit() else []
        if self.outcome is None:
            return []
        wanted = set(ids)
        picked = [item for item in self.outcome.videos if item.aweme_id in wanted]
        if not picked and self.outcome.videos:
            picked = [self.outcome.videos[0]]
        return picked

    def _on_right_click(self, event):
        row = self.tree.identify_row(event.y)
        if row:
            self.tree.selection_set(row)
        self._link_menu(event.x_root, event.y_root)
        return "break"

    def _link_menu(self, x: int | None = None, y: int | None = None) -> None:
        videos = self._link_targets()
        if not videos:
            messagebox.showinfo("没有可复制的链接", "先抓一批作品，或勾选几条。")
            return
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(
            label="复制视频页链接（浏览器能直接看）",
            command=lambda: self._copy_links(videos, "page"),
        )
        if any(item.play_url for item in videos):
            menu.add_command(
                label="复制 mp4 直链（给下载器，需 Referer）",
                command=lambda: self._copy_links(videos, "play"),
            )
            menu.add_command(
                label="复制 ffmpeg 下载命令",
                command=lambda: self._copy_links(videos, "ffmpeg"),
            )
        if x is not None and y is not None:
            menu.tk_popup(x, y)
        else:
            menu.tk_popup(self.btn_link.winfo_rootx(), self.btn_link.winfo_rooty()
                          + self.btn_link.winfo_height())

    def _copy_links(self, videos, kind: str) -> None:
        if kind == "page":
            payload = "\n".join(
                f"https://www.douyin.com/video/{item.aweme_id}" for item in videos
            )
            note = "视频页链接已复制（浏览器能直接看）"
        elif kind == "ffmpeg":
            payload = "\n".join(
                f'ffmpeg -headers "Referer: https://www.douyin.com/" -i "{item.play_url}" '
                f'-c copy "{item.aweme_id}.mp4"'
                for item in videos if item.play_url
            )
            note = "ffmpeg 命令已复制（Terminal 里粘上就能下）"
        else:
            payload = "\n".join(item.play_url for item in videos if item.play_url)
            note = ("mp4 直链已复制：带时效签名（通常几小时），过期后浏览器打开即 403；"
                    "要长期可用请复制视频页链接，或直接用「视频下载」")
        try:
            self.clipboard_clear()
            self.clipboard_append(payload)
            self.update_idletasks()
        except tk.TclError:
            return
        self.app.log_gui(f"✅ {note}", "ok")

    def _goto_chat(self) -> None:
        self.app.open_chat(video_ids=self.selected_ids())

    def _on_double_click(self, _event=None) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        index = int(selection[0])
        if index >= len(getattr(self, "_visible_keys", [])):
            return
        key = self._visible_keys[index]
        if not key:
            return
        if key.startswith("http"):
            webbrowser.open(key)
        elif key.isdigit():
            webbrowser.open(f"https://www.douyin.com/video/{key}")

    def open_folder(self) -> None:
        path = None
        if self.outcome is not None and self.outcome.export_path:
            path = self.outcome.export_path.parent
        elif self.comment_outcome is not None:
            # 评论是按「作品 ID」一个文件夹导出的，这里打开总目录，
            # 才能一次看到这次抓的所有视频（只开第一个子目录会以为只有一条）
            path = (self.comment_outcome.export_root
                    or (self.comment_outcome.export_paths[0].parent
                        if self.comment_outcome.export_paths else None))
        if not path or not path.exists():
            messagebox.showinfo("没有目录", "还没有导出过文件。")
            return
        os.startfile(str(path))
