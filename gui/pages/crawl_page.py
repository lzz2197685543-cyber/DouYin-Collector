"""单个功能页：选目标 → 选内容 → 开始 → 看进度。

四个功能（博主作品 / 搜索 / 评论 / 视频下载）**共用这一个页面控件**，由
:meth:`CrawlPage.enter_mode` 切换形态，侧栏点哪个功能就进哪个形态：

1. **博主作品** —— 主页链接 / 抖音号 / 昵称 → 全部作品信息表（可选下载视频、可选接着抓评论）；
2. **搜索** —— 关键词 → 综合 / 视频 两个页签（可筛选、可下载视频、可接着抓评论）；
3. **评论** —— 单条视频链接，或 CSV / Excel / TXT 清单 → 评论表，可勾"抓全部评论"；
4. **视频下载** —— 一条视频链接 → 一个 mp4（顺手报出这条视频的评论总数）。

为什么评论单独拎出来：评论是**作品级**的，和博主是谁无关。以前"单条视频/批量文件"两个
模式其实都只是评论的两种输入方式，合成一个"评论"再分输入方式更好懂。

为什么博主模式下"评论"是"抓完作品接着抓"：用户的心智是"我要这个博主的作品和评论"，
让他抓两次、再手动把 ID 传过去很蠢。实现上仍是两个任务串行跑（各开一次浏览器），
换来的是任何一步失败都不影响另一步的产物。

高度是紧张资源：左边一列放设置，右边是结果表和日志，日志区是唯一可伸缩的部分。
"""

from __future__ import annotations

import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import List, Optional, Tuple

from core import urls
from gui.pages.result_page import ResultPage
from gui.theme import (
    AMBER,
    BG,
    CARD,
    FONT_BODY,
    FONT_H1,
    FONT_SMALL,
    FONT_TINY,
    GREEN,
    RED,
    TEXT,
    TEXT_DIM,
    TEXT_MUTED,
)
from gui.widgets import (
    Banner,
    CheckBox,
    FlatButton,
    LabeledEntry,
    LogView,
    RoundedCard,
    SectionTitle,
    Segmented,
    StatChip,
    sc,
)
from services.blogger.job import CrawlOptions
from utils.config_store import SEARCH_LIMIT_CHOICES
from services.comment.job import CommentOptions
from services.search.models import FILTER_CHOICES, SearchFilters

LIMIT_CHOICES = ["全部作品", "最近 50 条", "最近 100 条", "最近 200 条", "最近 500 条"]
LIMIT_VALUES = {
    "全部作品": None, "最近 50 条": 50, "最近 100 条": 100,
    "最近 200 条": 200, "最近 500 条": 500,
}
FORMAT_CHOICES = ["CSV 表格", "Excel 工作簿", "JSON 数据"]
FORMAT_VALUES = {"CSV 表格": "csv", "Excel 工作簿": "excel", "JSON 数据": "json"}
COMMENT_LIMIT_CHOICES = ["20 条", "50 条", "100 条", "200 条", "500 条", "全部"]
COMMENT_LIMIT_VALUES = {
    "20 条": 20, "50 条": 50, "100 条": 100, "200 条": 200, "500 条": 500,
    # 0 = 不设上限，翻到服务端 has_more=0 为止（仍有一道 2 万条的安全阀）
    "全部": 0,
}

#: 四个功能的中文名。侧栏点哪个功能就进哪个形态，标题和日志文案都取这里。
MODE_TITLES = {
    "blogger": "博主作品",
    "search": "搜索",
    "comment": "评论",
    "download": "视频下载",
}

#: 搜索页签。GUI 只放**真的有用**的两个：综合 / 视频。
#: "用户"和"直播"已经不在搜索页里了 —— 用户可以在结果表里双击作者的主页，
#: 直播接口虽然是通的，但用户要的是"搜视频"，多两个页签只会让人犹豫点哪个。
#: （后端服务仍然支持 user / live 两种模式，CLI 和工具脚本还在用。）
SEARCH_TABS = [
    ("general", "综合"),
    ("video", "视频"),
]

#: 搜索筛选的取值表来自 services（界面和接口参数共用一份，别两边各写一遍）。
#: 服务端不认这些参数（见 services/search/models.py 的 SearchFilters），
#: 服务端筛选：filter_selected(JSON) + is_filter_search=1，选完直接是筛过的结果。
#: 界面上用弹窗里的下拉框而不是一排排分段按钮：四组条件竖排会把左侧栏挤溢出。
FILTER_GROUPS = FILTER_CHOICES

#: 评论的两种输入方式
COMMENT_INPUTS = [("link", "单条链接"), ("file", "批量文件")]
#: 下载模式：一条视频链接 / 一条 mp4 直链 / 一个作品清单文件
DOWNLOAD_INPUTS = [("link", "单条链接"), ("direct", "mp4 直链"), ("file", "批量文件")]
#: 批量文件到底怎么认（两个模式共用这句说明，省得用户猜）
FILE_HINT = ("认法：表头叫 aweme_id/作品ID 的那一列 → 链接里的 /video/数字 → "
             "裸的 19 位数字；一行堆多个也行，去重保序")

WELCOME = (
    "工作台已就绪。左侧设置任务，右侧会实时显示结果和运行日志。\n"
    "第一次使用请先在左下角扫码登录。"
)


class CrawlPage(tk.Frame):
    """三个功能共用这一个页面控件，靠 :meth:`enter_mode` 切换形态。

    为什么不拆成三个类：卡片布局、勾选项、日志区、进度条全是一样的，
    拆开就是三份要一起改的重复代码；而"当前是哪个功能"只是几处文案和
    可用状态不同。所以这里用 ``mode`` 参数化，标题和返回按钮跟着变。
    """

    def __init__(self, master, app, mode: str = "blogger") -> None:
        super().__init__(master, bg=BG)
        self.app = app
        self.mode = mode if mode in ("blogger", "search", "comment") else "blogger"
        self.search_mode = "general"
        self.comment_input = "link"
        self.download_input = "link"
        #: 点过「开始抓取」但 sec_uid 还在异步识别中：识别成功后自动接着开抓
        self._pending_start = False
        self._sec_uid = ""
        self._video_ids: List[str] = []
        self._file_path = ""
        #: 评论导出根目录。None = 默认「抖音评论」；从博主/搜索过来时由调用方指定
        self._comment_root: Optional[Path] = None
        self._prefer_comments = False
        self._progress_ratio = 0.0
        self._timer_job: Optional[str] = None
        self._started_at = 0.0

        self.columnconfigure(0, minsize=sc(356))
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)

        left = tk.Frame(self, bg=BG, width=sc(356))
        left.grid(row=0, column=0, sticky="nsew", padx=(0, sc(14)))
        left.grid_propagate(False)
        left.columnconfigure(0, weight=1)

        right = tk.Frame(self, bg=BG)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(0, weight=1)

        # ---------------- 左侧：任务设置 ----------------
        self.back_hint = tk.Label(
            left, text="", bg=BG, fg=TEXT_MUTED, font=FONT_TINY,
            anchor="w", justify="left", wraplength=sc(350),
        )
        self.back_hint.grid(row=0, column=0, sticky="ew", pady=(0, sc(8)))

        self.banner = Banner(left, tone="warn")
        self.banner.grid(row=1, column=0, sticky="ew", pady=(0, sc(10)))
        self.banner.hide()

        card_target = RoundedCard(left, padding=14)
        card_target.grid(row=2, column=0, sticky="ew")
        body = card_target.body

        SectionTitle(body, "1  选择目标").pack(fill="x", pady=(0, sc(2)))
        # 副标题按功能变：博主讲"链接/抖音号/昵称"，搜索讲"关键词"，评论讲"链接或文件"
        self.target_hint = tk.Label(
            body, text="", bg=CARD, fg=TEXT_MUTED, font=FONT_TINY,
            anchor="w", justify="left", wraplength=sc(320),
        )
        self.target_hint.pack(fill="x", pady=(0, sc(8)))

        # 二级切换：搜索模式下是四个页签，评论模式下是"单条链接 / 批量文件"。
        # 两个都建好、按模式显示/隐藏 —— 省得切模式时反复销毁控件。
        self.search_tabs = Segmented(
            body, SEARCH_TABS, bg=CARD, on_change=self._on_search_tab_change
        )
        self.comment_inputs = Segmented(
            body, COMMENT_INPUTS, bg=CARD, on_change=self._on_comment_input_change
        )
        self.download_inputs = Segmented(
            body, DOWNLOAD_INPUTS, bg=CARD, on_change=self._on_download_input_change
        )

        # ---------------- 搜索筛选（只有搜索模式显示） ----------------
        # 点「筛选」弹一个小窗：四组条件塞进左侧栏会把「任务设置」整张卡
        # 挤出可视区（左侧栏固定 328px 宽、没有滚动条），弹窗不占布局。
        self._filter_values = {key: values[0][0] for key, _label, values in FILTER_GROUPS}
        self.filter_bar = tk.Frame(body, bg=CARD)
        self.filter_toggle = FlatButton(
            self.filter_bar, "筛选", self.open_filter_dialog, variant="subtle",
            width=60, height=26, bg=CARD, font=FONT_TINY,
        )
        self.filter_toggle.pack(side="left")
        self.filter_summary = tk.Label(
            self.filter_bar, text="不筛选", bg=CARD, fg=TEXT_MUTED, font=FONT_TINY, anchor="w",
        )
        self.filter_summary.pack(side="left", padx=(sc(10), 0))

        # 导出上限：搜索时一次最多导出多少条。放在筛选行右边，因为用户是在这里
        # 才会想"这个关键词到底能搜多少"；只放设置页里翻不到（被反馈过）。
        self.export_limit_box = ttk.Combobox(
            self.filter_bar, values=SEARCH_LIMIT_CHOICES, state="readonly",
            style="Dark.TCombobox", width=6, font=FONT_TINY,
        )
        self.export_limit_box.set(str(self.app.settings.get("search_limit", 100)))
        self.export_limit_box.pack(side="right")
        self.export_limit_box.bind("<<ComboboxSelected>>", self._on_export_limit_change)
        tk.Label(self.filter_bar, text="导出上限", bg=CARD, fg=TEXT_MUTED,
                 font=FONT_TINY).pack(side="right", padx=(0, sc(6)))

        row = tk.Frame(body, bg=CARD)
        row.pack(fill="x")
        self.link_row = row

        self.link_entry = LabeledEntry(
            row, "博主主页链接",
            placeholder="https://www.douyin.com/user/MS4wLjABAAAA...", bg=CARD,
        )
        self.link_entry.pack(side="left", fill="x", expand=True)

        self.action_button = FlatButton(
            row, "识别", self.on_action, variant="ghost", width=74, height=40, bg=CARD
        )
        self.action_button.pack(side="left", padx=(sc(10), 0), pady=(sc(27), 0))

        self.link_hint = tk.Label(
            body, text="", bg=CARD, fg=TEXT_MUTED, font=FONT_TINY, anchor="w",
            justify="left", wraplength=sc(320),
        )
        self.link_hint.pack(fill="x", pady=(sc(6), 0))

        card_content = RoundedCard(left, padding=14)
        card_content.grid(row=3, column=0, sticky="ew", pady=(sc(10), 0))
        self.card_content = card_content
        cbody = card_content.body

        SectionTitle(
            cbody, "2  任务设置",
            subtitle="选择内容、范围和导出格式。",
        ).pack(fill="x", pady=(0, sc(8)))

        options_row = tk.Frame(cbody, bg=CARD)
        options_row.pack(fill="x")
        options_row.columnconfigure(0, weight=1)
        options_row.columnconfigure(1, weight=1)
        self.options_row = options_row

        self.var_meta = tk.BooleanVar(value=True)
        self.var_download = tk.BooleanVar(value=bool(app.settings.get("download_videos", False)))
        self.var_comments = tk.BooleanVar(value=False)
        self.var_commenters = tk.BooleanVar(value=False)

        self.cb_meta = CheckBox(options_row, "作品信息表", self.var_meta, bg=CARD,
                                forced=True, hint="标题/点赞/时长/直链")
        self.cb_meta.grid(row=0, column=0, sticky="w", pady=(0, sc(8)))

        self.cb_download = CheckBox(options_row, "下载视频文件", self.var_download, bg=CARD,
                                    hint="保存 mp4 到本地", command=self._on_download_toggle)
        self.cb_download.grid(row=0, column=1, sticky="w", pady=(0, sc(8)))

        self.cb_comments = CheckBox(options_row, "评论", self.var_comments, bg=CARD,
                                    hint="含评论人昵称/抖音号", command=self._on_comments_toggle)
        self.cb_comments.grid(row=1, column=0, sticky="w")

        self.cb_commenters = CheckBox(options_row, "评论人信息", self.var_commenters, bg=CARD,
                                      hint="补粉丝数（慢）")
        self.cb_commenters.grid(row=1, column=1, sticky="w")

        pick_row = tk.Frame(cbody, bg=CARD)
        pick_row.pack(fill="x", pady=(sc(10), 0))
        self.pick_row = pick_row

        # 「抓取范围」只对博主作品有意义（评论模式没有"范围"这回事），所以整块可隐藏
        self.scope_box = tk.Frame(pick_row, bg=CARD)
        self.scope_box.pack(fill="x", pady=(0, sc(8)))

        tk.Label(self.scope_box, text="抓取范围", bg=CARD, fg=TEXT_DIM,
                 font=FONT_SMALL).pack(side="left")
        self.limit_box = self._make_combo(self.scope_box, LIMIT_CHOICES, "全部作品")
        self.limit_box.pack(side="right")

        self.comment_limit_row = tk.Frame(pick_row, bg=CARD)
        self.comment_limit_row.pack(fill="x", pady=(0, sc(8)))
        self.each_label = tk.Label(self.comment_limit_row, text="每条视频评论", bg=CARD, fg=TEXT_DIM,
                                   font=FONT_SMALL)
        self.each_label.pack(side="left")
        self.comment_limit_box = self._make_combo(
            self.comment_limit_row, COMMENT_LIMIT_CHOICES,
            f"{int(app.settings.get('comment_limit', 50))} 条",
        )
        self.comment_limit_box.pack(side="right")

        self.format_row = tk.Frame(pick_row, bg=CARD)
        self.format_row.pack(fill="x")
        tk.Label(self.format_row, text="导出格式", bg=CARD, fg=TEXT_DIM,
                 font=FONT_SMALL).pack(side="left")
        self.format_box = self._make_combo(self.format_row, FORMAT_CHOICES, "CSV 表格")
        self.format_box.pack(side="right")

        action = tk.Frame(left, bg=BG)
        action.grid(row=4, column=0, sticky="ew", pady=(sc(12), 0))
        self.action = action

        button_row = tk.Frame(action, bg=BG)
        button_row.pack(fill="x")

        self.start_button = FlatButton(
            button_row, "开始抓取", self.start_crawl, variant="primary",
            width=158, height=44, bg=BG,
        )
        self.start_button.pack(side="left")

        self.stop_button = FlatButton(
            button_row, "停止", self.app.stop_crawl, variant="danger",
            width=82, height=44, bg=BG,
        )
        self.stop_button.pack(side="left", padx=(sc(10), 0))
        self.stop_button.set_enabled(False)

        self.action_hint = tk.Label(
            action, text="准备好了就点开始", bg=BG, fg=TEXT_MUTED,
            font=FONT_SMALL, anchor="w", justify="left", wraplength=sc(350),
        )
        self.action_hint.pack(fill="x", pady=(sc(8), 0))

        # ---------------- 右侧：结果 + 运行状态 ----------------
        self.result_page = ResultPage(right, app, embedded=True)
        self.result_page.grid(row=0, column=0, sticky="nsew")

        # 下载模式用这张卡代替结果表：下一条 mp4 根本没有"作品列表/评论"可看，
        # 摆一张空表格只会让人以为哪里出错了。
        self.download_card = self._build_download_card(right)
        self.download_card.grid(row=0, column=0, sticky="nsew")
        self.download_card.grid_remove()

        log_card = RoundedCard(right, padding=0)
        log_card.grid(row=1, column=0, sticky="nsew", pady=(sc(10), 0))
        lbody = log_card.body

        head = tk.Frame(lbody, bg=CARD)
        head.pack(fill="x", padx=sc(16), pady=(sc(12), sc(8)))

        tk.Label(head, text="运行日志", bg=CARD, fg=TEXT, font=FONT_BODY).pack(side="left")

        self.clear_button = FlatButton(
            head, "清空", self.log_view_clear, variant="subtle",
            width=54, height=24, bg=CARD, font=FONT_TINY,
        )
        self.clear_button.pack(side="right")

        chips = tk.Frame(head, bg=CARD)
        chips.pack(side="right", padx=(0, sc(14)))
        self.c_count = StatChip(chips, "已抓取", "0 条", bg=CARD, accent=RED)
        self.c_count.pack(side="left", padx=(0, sc(14)))
        self.c_page = StatChip(chips, "进度", "0 页", bg=CARD)
        self.c_page.pack(side="left", padx=(0, sc(14)))
        self.c_time = StatChip(chips, "用时", "0 秒", bg=CARD)
        self.c_time.pack(side="left")

        self.progress = tk.Frame(lbody, bg=CARD, height=sc(3))
        self.progress.pack(fill="x", padx=sc(16), pady=(0, sc(8)))
        self.progress_bar = tk.Frame(self.progress, bg=RED, height=sc(3))
        self.progress.bind("<Configure>", self._paint_progress)

        self.log_view = LogView(lbody, bg=CARD, height=5)
        self.log_view.pack(fill="both", expand=True, padx=sc(12), pady=(0, sc(12)))

        self.log(WELCOME, "step")
        self.apply_mode(self.mode)

    # ------------------------------------------------------------------ 构件

    def _make_combo(self, parent, choices, default) -> ttk.Combobox:
        box = ttk.Combobox(
            parent, values=choices, state="readonly", style="Dark.TCombobox",
            font=FONT_SMALL, width=12,
        )
        box.set(default)
        return box

    # ------------------------------------------------------------------ 模式

    def page_title(self) -> str:
        return MODE_TITLES.get(self.mode, "采集")

    # ------------------------------------------------------------------ 下载结果

    def _build_download_card(self, parent) -> RoundedCard:
        """下载模式右侧那张卡：下载完显示文件信息和「打开所在文件夹」。"""
        card = RoundedCard(parent, padding=0)
        body = card.body

        self.dl_title = tk.Label(body, text="还没有下载", bg=CARD, fg=TEXT,
                                 font=FONT_H1, anchor="w")
        self.dl_title.pack(fill="x", padx=sc(16), pady=(sc(14), 0))

        self.dl_meta = tk.Label(
            body, text="粘贴一条视频链接，点「下载视频」。", bg=CARD, fg=TEXT_MUTED,
            font=FONT_SMALL, anchor="w", justify="left", wraplength=sc(560),
        )
        self.dl_meta.pack(fill="x", padx=sc(16), pady=(sc(6), 0))

        self.dl_path = tk.Label(
            body, text="", bg=CARD, fg=GREEN, font=FONT_TINY, anchor="w",
            justify="left", wraplength=sc(560),
        )
        self.dl_path.pack(fill="x", padx=sc(16), pady=(sc(6), 0))

        buttons = tk.Frame(body, bg=CARD)
        buttons.pack(fill="x", padx=sc(16), pady=(sc(12), sc(16)))
        self.dl_open = FlatButton(
            buttons, "打开所在文件夹", self._open_download_dir, variant="ghost",
            width=124, height=32, bg=CARD, font=FONT_SMALL,
        )
        self.dl_open.pack(side="left")
        self.dl_open.set_enabled(False)
        FlatButton(
            buttons, "清空", self._clear_download_card, variant="subtle",
            width=64, height=32, bg=CARD, font=FONT_SMALL,
        ).pack(side="left", padx=(sc(8), 0))

        self._download_path: Optional[Path] = None
        return card

    def show_download(self, outcome) -> None:
        """下载结束后填这张卡（也顺手把「打开所在文件夹」点亮）。"""
        self._download_path = Path(outcome.path) if outcome.path else None
        self.dl_open.set_enabled(bool(self._download_path))
        self.dl_title.configure(text=(outcome.title or "（无标题）")[:60])
        bits = []
        if outcome.author:
            bits.append(f"作者 {outcome.author}")
        if outcome.duration_s:
            bits.append(f"{outcome.duration_s:.0f} 秒")
        if outcome.size:
            bits.append(f"{outcome.size / 1024 / 1024:.1f} MB")
        bits.append(f"评论 {outcome.comment_count:,} 条")
        self.dl_meta.configure(text="  ·  ".join(bits), fg=TEXT_DIM)
        self.dl_path.configure(
            text=str(outcome.path) if outcome.path else "", fg=GREEN
        )

    def _clear_download_card(self) -> None:
        self._download_path = None
        self.dl_open.set_enabled(False)
        self.dl_title.configure(text="还没有下载")
        self.dl_meta.configure(text="粘贴一条视频链接，点「下载视频」。", fg=TEXT_MUTED)
        self.dl_path.configure(text="")

    def _open_download_dir(self) -> None:
        import os

        if self._download_path is None:
            return
        folder = self._download_path.parent
        if not folder.exists():
            messagebox.showinfo("没有目录", "文件夹不存在了，可能被移走了。")
            return
        os.startfile(str(folder))

    def enter_mode(self, mode: str) -> None:
        """侧栏切功能时调用：换形态、清掉上一次残留的输入。"""
        if mode not in ("blogger", "search", "comment", "download"):
            mode = "blogger"
        self.mode = mode
        # 上一次的识别结果不能带过来，否则用户会拿旧 sec_uid 去抓新博主
        self._sec_uid = ""
        self._video_ids = []
        self._file_path = ""
        self._direct_url = ""
        self._direct_title = ""
        self._comment_root = None
        self.comment_input = "link"
        self.download_input = "link"
        #: 用户点了「开始抓取」但 sec_uid 还没识别出来时置位：
        #: 识别成功后自动接着开抓，不用再点一次（以前就是这里"点了没反应"）
        self._pending_start = False
        self.link_entry.set("")
        if mode == "download":
            self._clear_download_card()
        self.reset_progress()
        self.apply_mode(mode)

    def _on_export_limit_change(self, _event=None) -> None:
        """搜索页直接改导出上限：马上落盘，下一次搜索就生效。"""
        try:
            value = int(self.export_limit_box.get())
        except (TypeError, ValueError):
            return
        self.app.settings["search_limit"] = max(10, value)
        from utils import config_store

        config_store.save(self.app.settings)
        self.link_hint.configure(
            text=f"这次搜索最多导出 {self.app.settings['search_limit']} 条",
            fg=TEXT_MUTED,
        )

    def _on_search_tab_change(self, key: str) -> None:
        self.search_mode = key
        hint = {
            "general": "综合：视频为主，偶尔夹带用户卡片；结果是视频列表，可直接导出",
            "video": "视频：只看视频块（接口返回和综合几乎一样，少收用户卡片）",
        }.get(key, "")
        self.link_hint.configure(text=hint, fg=TEXT_MUTED)

    # ------------------------------------------------------------------ 筛选

    def _on_filter_change(self) -> None:
        filters = self.search_filters()
        if filters.active():
            self.filter_summary.configure(
                text=f"{filters.describe()}（服务端筛）", fg=AMBER
            )
        else:
            self.filter_summary.configure(text="不筛选", fg=TEXT_MUTED)

    def search_filters(self) -> SearchFilters:
        """把弹窗里选的四组条件翻译成 :class:`SearchFilters`。"""
        values = dict(self._filter_values)
        return SearchFilters(
            sort=values.get("sort", "general"),
            publish=values.get("publish", "all"),
            duration=values.get("duration", "all"),
            content=values.get("content", "all"),
        )

    def open_filter_dialog(self) -> None:
        """搜索筛选弹窗。

        为什么是弹窗：四组条件下拉框竖排在左侧栏要 130px，「任务设置」那张卡
        会被顶出可视区（左侧栏固定宽、没滚动条），用户根本点不到「开始抓取」。
        弹窗只占一次交互，而且"点筛选按钮设置筛选"本来就是这种形状。
        """
        if getattr(self, "_filter_dialog", None) is not None:
            try:
                self._filter_dialog.lift()
                return
            except tk.TclError:
                self._filter_dialog = None

        dialog = tk.Toplevel(self)
        self._filter_dialog = dialog
        dialog.title("搜索筛选")
        dialog.configure(bg=CARD)
        dialog.resizable(False, False)
        dialog.transient(self.winfo_toplevel())

        body = tk.Frame(dialog, bg=CARD)
        body.pack(fill="both", expand=True, padx=sc(18), pady=sc(14))

        tk.Label(
            body, text="选完直接按条件搜（抖音接口支持这些筛选），"
                       "结果就是筛过的，不用再多翻几页凑候选。",
            bg=CARD, fg=TEXT_MUTED, font=FONT_TINY, anchor="w", justify="left",
            wraplength=sc(330),
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, sc(12)))

        combos = {}
        for index, (key, label, options) in enumerate(FILTER_GROUPS, start=1):
            tk.Label(body, text=label, bg=CARD, fg=TEXT_DIM, font=FONT_SMALL,
                     anchor="w").grid(row=index, column=0, sticky="w", pady=sc(4))
            texts = [text for _value, text in options]
            combo = ttk.Combobox(
                body, values=texts, state="readonly", width=12,
                font=FONT_SMALL, style="Dark.TCombobox",
            )
            current = self._filter_values.get(key)
            mapping = {value: text for value, text in options}
            combo.set(mapping.get(current, texts[0]))
            combo.grid(row=index, column=1, sticky="we", padx=(sc(12), 0), pady=sc(4))
            combos[key] = (combo, {text: value for value, text in options})

        buttons = tk.Frame(body, bg=CARD)
        buttons.grid(row=len(FILTER_GROUPS) + 1, column=0, columnspan=2,
                     sticky="e", pady=(sc(14), 0))

        def apply_and_close() -> None:
            for key, (combo, mapping) in combos.items():
                self._filter_values[key] = mapping.get(combo.get(), self._filter_values[key])
            self._on_filter_change()
            self._close_filter_dialog()

        def reset() -> None:
            for key, _label, options in FILTER_GROUPS:
                self._filter_values[key] = options[0][0]
            self._on_filter_change()
            self._close_filter_dialog()

        FlatButton(buttons, "重置", reset, variant="ghost", width=64, height=30,
                   bg=CARD, font=FONT_SMALL).pack(side="left", padx=(0, sc(8)))
        FlatButton(buttons, "取消", self._close_filter_dialog, variant="ghost",
                   width=64, height=30, bg=CARD, font=FONT_SMALL).pack(side="left", padx=(0, sc(8)))
        FlatButton(buttons, "确定", apply_and_close, variant="primary",
                   width=64, height=30, bg=CARD, font=FONT_SMALL).pack(side="left")

        dialog.protocol("WM_DELETE_WINDOW", self._close_filter_dialog)
        dialog.bind("<Escape>", lambda _e: self._close_filter_dialog())
        # 方便探针/测试直接触发「确定」（不想为了点按钮去模拟鼠标事件）
        dialog.apply = apply_and_close
        dialog.update_idletasks()
        # 贴在「筛选」按钮右侧，别跳到屏幕中间让人找
        x = self.filter_toggle.winfo_rootx()
        y = self.filter_toggle.winfo_rooty() + self.filter_toggle.winfo_height() + 6
        dialog.geometry(f"+{x}+{y}")
        dialog.grab_set()
        dialog.focus_set()

    def _close_filter_dialog(self) -> None:
        dialog = getattr(self, "_filter_dialog", None)
        self._filter_dialog = None
        if dialog is not None:
            try:
                dialog.grab_release()
                dialog.destroy()
            except tk.TclError:
                pass

    def _on_comment_input_change(self, key: str) -> None:
        self.comment_input = key
        self._apply_comment_input()

    def _apply_comment_input(self) -> None:
        """评论模式下的两种输入：单条链接 / 批量文件。"""
        if self.comment_input == "file":
            self.link_entry.set_label("作品清单文件")
            self.link_entry.set_placeholder("选择 CSV / Excel / TXT 文件…")
            self.action_button.set_text("选文件")
            self.link_hint.configure(text=FILE_HINT, fg=TEXT_MUTED)
        else:
            self.link_entry.set_label("视频链接 / 作品 ID")
            self.link_entry.set_placeholder("https://www.douyin.com/video/7300000000000000000")
            self.action_button.set_text("识别")
            self.link_hint.configure(text="", fg=TEXT_MUTED)

    def _on_download_input_change(self, key: str) -> None:
        self.download_input = key
        self._video_ids = []
        self._file_path = ""
        self._direct_url = ""
        self.link_entry.set("")
        self._apply_download_input()

    def _apply_download_input(self) -> None:
        """下载模式的三种输入：视频链接 / mp4 直链 / 作品清单文件。"""
        if self.download_input == "file":
            self.link_entry.set_label("作品清单文件")
            self.link_entry.set_placeholder("选择 CSV / Excel / TXT 文件…")
            self.action_button.set_text("选文件")
            self.link_hint.configure(text=FILE_HINT, fg=TEXT_MUTED)
        elif self.download_input == "direct":
            self.link_entry.set_label("mp4 直链（v3-web / v11-weba…）")
            self.link_entry.set_placeholder("https://v3-web.douyinvod.com/…/video.mp4")
            self.action_button.set_text("识别")
            self.link_hint.configure(
                text="直链带时效签名（通常几小时）：过期后浏览器打开就是 403。"
                     "本工具下载会自动带 Referer，拿到链接请尽快用；过期就回去重新取。",
                fg=TEXT_MUTED,
            )
        else:
            self.link_entry.set_label("视频链接 / 作品 ID")
            self.link_entry.set_placeholder("https://www.douyin.com/video/7300000000000000000")
            self.action_button.set_text("识别")
            self.link_hint.configure(text="", fg=TEXT_MUTED)

    def apply_mode(self, mode: str) -> None:
        """把界面调成某个功能的形态。

        "作品信息表/下载视频/评论" 在博主模式下都可选；搜索模式下同样可选 ——
        搜到视频后想下载、想接着抓评论，都在这页勾好，点「搜索」一次跑完；
        评论模式下评论是必选项（不抓评论就没别的事可做）；
        下载模式只下载单条视频，没有"选择内容"这一步，所以整张卡收起来。
        """
        self.mode = mode
        blogger = mode == "blogger"
        search = mode == "search"
        comment = mode == "comment"
        download = mode == "download"

        self.back_hint.configure(
            text={"blogger": "把一个博主的作品整理成表格，可选下载与评论",
                  "search": "按关键词搜视频，可筛选、可下载、可接着抓评论",
                  "comment": "抓单条视频或批量清单里的评论与评论人",
                  "download": "给一条视频链接，把 mp4 下到本地"}.get(mode, "")
        )
        self.target_hint.configure(
            text={
                "blogger": "主页链接、抖音号、昵称都认；识别成功后才能开始抓取",
                "search": "输入关键词；勾上「下载视频」「评论」的话，搜完会自动接着做",
                "comment": "单条就贴视频链接，批量就选一个文件；评论是作品级的，跟博主是谁无关",
                "download": "粘贴视频链接或作品 ID，识别后点「下载视频」",
            }.get(mode, "")
        )

        # 二级切换只显示当前模式需要的那个（搜索页签 / 评论输入方式）
        self.search_tabs.pack_forget()
        self.comment_inputs.pack_forget()
        self.download_inputs.pack_forget()
        self.filter_bar.pack_forget()
        if search:
            self.search_tabs.pack(fill="x", pady=(0, sc(6)), before=self.link_row)
            self.filter_bar.pack(fill="x", pady=(0, sc(8)), before=self.link_row)
        elif comment:
            self.comment_inputs.pack(fill="x", pady=(0, sc(10)), before=self.link_row)
        elif download:
            self.download_inputs.pack(fill="x", pady=(0, sc(10)), before=self.link_row)

        # 下载模式没有"选择内容"，整张卡收起来（否则只剩个空标题）；
        # 右侧也从结果表换成下载卡片 —— 一条 mp4 没有作品列表可看。
        if download:
            self.card_content.grid_remove()
            self.result_page.grid_remove()
            self.download_card.grid()
        else:
            self.card_content.grid()
            self.download_card.grid_remove()
            self.result_page.grid()

        self.cb_meta.set_state(locked=not (blogger or search), forced=(blogger or search))
        self.cb_download.set_state(locked=not (blogger or search))
        # 评论模式：评论是必选；博主/搜索：可选
        self.cb_comments.set_state(forced=comment, locked=download)
        self.cb_commenters.set_state(locked=download)
        # 搜索模式照样导出视频表；评论模式只有评论，作品信息表没意义
        self.var_meta.set(True if (blogger or search) else False)
        if comment:
            self.var_comments.set(True)
        elif search:
            self.var_comments.set(False)
        elif self._prefer_comments is not None and self.mode != "download":
            self.var_comments.set(self._prefer_comments)

        # 勾选项对博主 / 搜索都有效（搜索也能顺带下载视频、抓评论）；
        # 下载模式整张卡都收起来了，这里 pack 了也看不见。
        self.options_row.pack(fill="x", before=self.pick_row)
        # 搜索模式：每条视频的评论上限要用（搜完接着抓评论），但"抓取范围"没意义
        self.comment_limit_row.pack(fill="x", pady=(0, sc(8)), before=self.format_row)

        for checkbox in (self.cb_meta, self.cb_download, self.cb_comments, self.cb_commenters):
            checkbox.grid_remove()
        if blogger or search:
            self.cb_meta.grid(row=0, column=0, sticky="w", pady=(0, sc(8)))
            self.cb_download.grid(row=0, column=1, sticky="w", pady=(0, sc(8)))
            self.cb_comments.grid(row=1, column=0, sticky="w")
            self.cb_commenters.grid(row=1, column=1, sticky="w")
        elif comment:
            self.cb_comments.grid(row=0, column=0, sticky="w")
            self.cb_commenters.grid(row=0, column=1, sticky="w")

        if blogger:
            self.scope_box.pack(fill="x", pady=(0, sc(8)), before=self.comment_limit_row)
        else:
            self.scope_box.pack_forget()
        self.limit_box.configure(state="readonly" if blogger else "disabled")
        self.comment_limit_box.configure(state="readonly" if (comment or search) else "disabled")
        self._on_comments_toggle(persist=False)

        if blogger:
            self.action_button.pack(side="left", padx=(sc(10), 0), pady=(sc(27), 0))
            self.link_entry.set_label("博主主页链接")
            self.link_entry.set_placeholder("https://www.douyin.com/user/MS4wLjABAAAA... 或抖音号")
            self.action_button.set_text("识别")
            self.start_button.set_text("开始抓取")
            self.action_hint.configure(text="准备好了就点开始")
            self.link_hint.configure(text="", fg=TEXT_MUTED)
        elif search:
            # 搜索模式下"开始抓取"就是搜索，不需要旁边再放一个按钮
            self.action_button.pack_forget()
            self.link_entry.set_label("搜索关键词")
            self.link_entry.set_placeholder("电商agent、AI 剪辑、某个抖音号…")
            self.start_button.set_text("搜索")
            self.action_hint.configure(text="输关键词，点「搜索」")
            self._on_search_tab_change(self.search_mode)
            self._on_filter_change()
        elif download:
            self.action_button.pack(side="left", padx=(sc(10), 0), pady=(sc(27), 0))
            self.start_button.set_text("下载视频")
            self.action_hint.configure(text="粘贴链接，点「下载视频」")
            self._apply_download_input()
        else:
            self.action_button.pack(side="left", padx=(sc(10), 0), pady=(sc(27), 0))
            self.start_button.set_text("抓取评论")
            self.action_hint.configure(text="准备好了就点开始")
            self._apply_comment_input()

        self.result_page.switch_context("search" if search else ("comment" if comment else "blogger"))
        self.c_page.set("0 页" if blogger else "0 / 0")

    def _on_comments_toggle(self, persist: bool = True) -> None:
        self.comment_limit_box.configure(
            state="readonly" if self.var_comments.get() else "disabled"
        )
        if persist:
            self._prefer_comments = bool(self.var_comments.get())

    def _on_download_toggle(self) -> None:
        self.app.settings["download_videos"] = bool(self.var_download.get())
        from utils import config_store

        config_store.save(self.app.settings)
        if self.var_download.get():
            self.link_hint.configure(
                text="视频会下到导出目录的「视频」子文件夹，几百条会占用较多磁盘。",
                fg=TEXT_MUTED,
            )

    # ------------------------------------------------------------------ 进度

    def _paint_progress(self, _event=None) -> None:
        # ratio 为 0 时要把红条彻底取消映射：place(width=0) 在 Tk 里仍会留下
        # 1~3 像素的红点，看着像界面上的脏点。
        if self._progress_ratio <= 0:
            self.progress_bar.place_forget()
            return
        width = int(self.progress.winfo_width() * self._progress_ratio)
        self.progress_bar.place(x=0, y=0, relheight=1, width=max(2, width))

    def _set_progress(self, ratio: float) -> None:
        self._progress_ratio = max(0.0, min(1.0, ratio))
        self._paint_progress()

    def reset_progress(self) -> None:
        self._progress_ratio = 0.0
        self._paint_progress()
        self.c_count.set("0 条")
        self.c_page.set("0 页" if self.mode == "blogger" else "0 / 0")
        self.c_time.set("0 秒")
        self._started_at = time.time()
        self._tick()

    def _tick(self) -> None:
        """每半秒刷一次用时。抓取线程不碰界面，时间显示由主线程驱动。"""
        if self._timer_job is not None:
            try:
                self.after_cancel(self._timer_job)
            except Exception:  # noqa: BLE001
                pass
            self._timer_job = None
        if self.app.running is not None:
            self.c_time.set(f"{int(time.time() - self._started_at)} 秒")
            self._timer_job = self.after(500, self._tick)

    def on_page(self, page_no: int, total: int) -> None:
        """作品抓取：一页一次。"""
        self.c_page.set(f"{page_no} 页")
        self.c_count.set(f"{total} 条")
        # 总页数事先不知道，用"渐近"进度条：每页推进剩余距离的 18%，永远不到顶，
        # 结束时才补满。这样不会出现"卡在 99% 不动"的假象。
        self._set_progress(self._progress_ratio + (1 - self._progress_ratio) * 0.18)
        self.action_hint.configure(text=f"正在抓第 {page_no} 页 · 已获取 {total} 条")

    def on_comment_video(self, index: int, total: int, aweme_id: str, count: int) -> None:
        """评论抓取：一条视频一次。"""
        self.c_page.set(f"{index} / {total}")
        self.c_count.set(f"{count} 条")
        self._set_progress(index / max(1, total))
        self.action_hint.configure(text=f"正在抓第 {index}/{total} 条视频的评论")

    def bump_comments(self, count: int) -> None:
        self.c_count.set(f"{count} 条")

    # ------------------------------------------------------------------ 状态

    def set_running(self, busy: bool, what: str = "") -> None:
        self.start_button.set_enabled(not busy)
        self.stop_button.set_enabled(busy and what in ("crawl", "comments"))
        self.action_button.set_enabled(not busy)
        if busy and what == "login":
            self.action_hint.configure(text="浏览器已打开，请扫码登录…")
        elif busy and what == "crawl":
            self.action_hint.configure(text="正在抓取作品…")
        elif busy and what == "comments":
            self.action_hint.configure(text="正在抓取评论…")
        elif busy and what == "search":
            self.action_hint.configure(text="正在搜索…")
        elif busy and what == "download":
            self.action_hint.configure(text="正在下载视频…")
        elif not busy:
            if self._progress_ratio > 0.05:
                self._set_progress(1.0)
            self.action_hint.configure(
                text={
                    "search": "点「搜索」开始找内容",
                    "download": "粘贴链接，点「下载视频」",
                }.get(self.mode, "准备好了就点开始")
            )

    def on_login_changed(self, state: dict) -> None:
        if state["valid"]:
            self.banner.hide()
        else:
            if state["cookie_count"]:
                self.banner.set(
                    f"登录态已过期（{state.get('expires_at') or '未知时间'}），"
                    "请点左下角「扫码登录」重新授权。",
                    "warn",
                )
            else:
                self.banner.set(
                    "还没有登录。先点左下角「扫码登录」，扫一次之后就不用再开浏览器了。",
                    "info",
                )
            self.banner.show()

    def log(self, text: str, level: str = "info") -> None:
        for line in str(text).splitlines() or [""]:
            self.log_view.append(line, level)

    def log_view_clear(self) -> None:
        self.log_view.clear()

    # ------------------------------------------------------------------ 交互

    def on_action(self) -> None:
        if self.mode == "comment" and self.comment_input == "file":
            self.choose_file()
        elif self.mode == "download" and self.download_input == "file":
            self.choose_file()
        else:
            self.parse_link()

    def choose_file(self) -> None:
        path = filedialog.askopenfilename(
            title="选择作品清单",
            filetypes=[
                ("表格 / 文本", "*.csv *.xlsx *.xlsm *.txt *.json"),
                ("Excel 工作簿", "*.xlsx *.xlsm"),
                ("CSV 表格", "*.csv"),
                ("所有文件", "*.*"),
            ],
        )
        if not path:
            return
        # 先把人家的文件铺开：勾行、指列，确认之后才往下走
        from gui.pages import file_preview

        try:
            selection = file_preview.choose(self, path)
        except urls.BadLinkError as exc:
            self._video_ids = []
            self.link_hint.configure(text=str(exc), fg=RED)
            return
        if selection is None:
            self.link_hint.configure(text="没有选中任何行，文件未生效", fg=TEXT_MUTED)
            return
        self._video_ids = list(selection.ids)
        self._file_path = path
        self.link_entry.set(path)
        skipped = selection.rows_selected - len(selection.ids)
        detail = f"，其中 {skipped} 行认不出 ID 已跳过" if skipped else ""
        self.link_hint.configure(
            text=f"✅ 已选 {len(selection.ids)} 条作品 · 链接列「{selection.column_name}」"
                 f"{detail}",
            fg=GREEN,
        )
        self.log(f"导入 {Path(path).name}：勾选 {selection.rows_selected} 行，"
                 f"认出 {len(selection.ids)} 条作品（列：{selection.column_name}）")

    def parse_link(self) -> None:
        raw = self.link_entry.get()
        if not raw:
            self.link_hint.configure(
                text="先粘贴链接" if self.mode == "blogger" else "先粘贴视频链接或作品 ID",
                fg=AMBER,
            )
            return

        if self.mode == "search":
            self.link_hint.configure(text="点了「搜索」才会联网，按页签看结果", fg=TEXT_MUTED)
            return

        # 下载模式的「mp4 直链」：不解析 ID，只校验它是一条 http(s) 链接
        if self.mode == "download" and self.download_input == "direct":
            url = raw.strip()
            if not url.lower().startswith(("http://", "https://")):
                self._direct_url = ""
                self.link_hint.configure(text="直链要以 http:// 或 https:// 开头", fg=RED)
                return
            self._direct_url = url
            self._video_ids = []
            self.link_hint.configure(
                text="✅ 已识别直链：下载时自动带 Referer；签名过期会报 403。", fg=GREEN,
            )
            return

        # 评论（单条）和视频下载都只要一个作品 ID，识别方式一样
        if self.mode == "download" or (self.mode == "comment" and self.comment_input == "link"):
            try:
                video_id = urls.parse_video(raw)
            except urls.BadLinkError as exc:
                self._video_ids = []
                self.link_hint.configure(text=str(exc), fg=RED)
                return
            self._video_ids = [video_id]
            self.link_hint.configure(text=f"✅ 已识别作品 ID：{video_id}", fg=GREEN)
            return

        try:
            sec_uid = urls.parse(raw)
        except urls.BadLinkError as exc:
            self._sec_uid = ""
            if urls.looks_like_keyword(raw):
                # 昵称/抖音号：需要联网搜索，交给 app 里的搜索流程
                self.link_hint.configure(text=f"{exc}，正在搜索…", fg=AMBER)
                self.app.search_blogger(raw, on_hit=self._on_search_hit)
                return
            self.link_hint.configure(text=str(exc), fg=RED)
            return
        self._sec_uid = sec_uid
        self.link_hint.configure(text=f"✅ 已识别 sec_uid：{sec_uid}", fg=GREEN)

    def _on_search_hit(self, hit) -> None:
        """搜索命中后回填。选择哪一个是 app 弹窗做的，这里只负责显示结果。"""
        if hit is None:
            self._sec_uid = ""
            self._pending_start = False
            self.link_hint.configure(text="没有搜到这个博主，换个抖音号或直接粘主页链接", fg=RED)
            return
        self._sec_uid = hit.sec_uid
        self.link_hint.configure(
            text=f"✅ 搜到：{hit.nickname}（抖音号 {hit.unique_id or '—'}）"
                 f" 粉丝 {hit.follower_count:,} · {hit.sec_uid}",
            fg=GREEN,
        )
        if self._pending_start:
            # 用户上一次点「开始抓取」时还没识别完，这里替他补上这一下
            self._pending_start = False
            self.after(120, self.start_crawl)

    def _comment_options(self, video_ids: List[str]) -> CommentOptions:
        return CommentOptions(
            video_ids=list(video_ids),
            # 0 = 全部（翻到 has_more=0，仍有一道 2 万条的安全阀）
            per_video_limit=COMMENT_LIMIT_VALUES.get(self.comment_limit_box.get(), 50),
            include_commenters=bool(self.var_commenters.get()),
            fmt=FORMAT_VALUES.get(self.format_box.get(), "csv"),
            headless=bool(self.app.settings.get("headless", True)),
            min_interval=float(self.app.settings.get("min_interval", 1.2)),
            # 从哪来就落到哪：博主 → <博主>/评论；搜索 → 搜索_<词>/评论；单条 → 抖音评论
            export_root=self._comment_root,
            origin="blogger" if self.mode == "blogger" else "video",
        )

    def build_task(self) -> Tuple[Optional[CrawlOptions], Optional[CommentOptions]]:
        """把界面状态翻译成任务。返回 (作品任务, 评论任务)，都可以是 None。"""
        fmt = FORMAT_VALUES.get(self.format_box.get(), "csv")

        if self.mode == "blogger":
            link = self.link_entry.get()
            if not link:
                messagebox.showinfo("缺少链接", "先粘贴博主主页链接或抖音号。")
                return None, None
            if not self._sec_uid:
                self._pending_start = True
                self.parse_link()
                if not self._sec_uid:
                    # 昵称/抖音号走的是异步搜索，结果到了 _on_search_hit 会接着开抓
                    return None, None

            crawl = CrawlOptions(
                # 用识别出来的 sec_uid，而不是输入框里的原文：
                # 昵称/抖音号在任务层是解析不了的（那边只认链接和 sec_uid），
                # 以前这里把"宁夏博物馆"原样丢下去，任务直接报错退出。
                link=self._sec_uid or link,
                limit=LIMIT_VALUES.get(self.limit_box.get()),
                fmt=fmt,
                headless=bool(self.app.settings.get("headless", True)),
                page_size=int(self.app.settings.get("page_size", 18)),
                max_pages=int(self.app.settings.get("max_pages", 300)),
                min_interval=float(self.app.settings.get("min_interval", 1.2)),
                download_videos=bool(self.var_download.get()),
            )
            comments = self._comment_options([]) if self.var_comments.get() else None
            return crawl, comments

        if self.mode == "search":
            return None, None

        # 评论模式：单条链接 / 批量文件，都归成一批作品 ID
        if not self._video_ids:
            if self.comment_input == "file":
                messagebox.showinfo("缺少文件", "先点「选文件」，挑一个作品清单（CSV / Excel / TXT）。")
                return None, None
            self.parse_link()
            if not self._video_ids:
                return None, None
        return None, self._comment_options(self._video_ids)

    def start_crawl(self) -> None:
        # 搜索模式下这个按钮就是"搜索"
        if self.mode == "search":
            keyword = self.link_entry.get().strip()
            if not keyword:
                self.link_hint.configure(text="先输入搜索关键词", fg=AMBER)
                return
            self.app.search_keyword(
                keyword, self.search_mode,
                fmt=FORMAT_VALUES.get(self.format_box.get(), "csv"),
                filters=self.search_filters(),
                download=bool(self.var_download.get()),
                comments=bool(self.var_comments.get()) or bool(self.var_commenters.get()),
                commenters=bool(self.var_commenters.get()),
                comment_limit=COMMENT_LIMIT_VALUES.get(self.comment_limit_box.get(), 50),
            )
            return

        # 下载模式：单条直接下；批量文件交给批量任务（一个浏览器下完所有）
        if self.mode == "download":
            if self.download_input == "direct":
                if not self._direct_url:
                    self.parse_link()
                if not self._direct_url:
                    return
                self.app.start_download_url(self._direct_url, self._direct_title)
                return
            if not self._video_ids:
                if self.download_input == "file":
                    messagebox.showinfo("缺少文件", "先点「选文件」，挑一个作品清单。")
                    return
                self.parse_link()
                if not self._video_ids:
                    return
            if self.download_input == "file" or len(self._video_ids) > 1:
                self.app.start_download_batch(self._video_ids)
            else:
                self.app.start_download(self._video_ids[0])
            return

        crawl, comments = self.build_task()
        if crawl is None and comments is None:
            return
        self.app.start_task(crawl, comments)

    # 供结果页"抓这些作品的评论"调用
    def start_comments_for(self, video_ids: List[str], titles=None,
                           export_root=None) -> None:
        if not video_ids:
            messagebox.showinfo("没有作品", "结果页里还没有作品可以抓评论。")
            return
        options = self._comment_options(video_ids)
        options.titles = dict(titles or {})
        # 结果页知道这批作品是从哪来的（博主 / 搜索），目录就跟着它走
        options.export_root = export_root
        self.app.start_task(None, options)
