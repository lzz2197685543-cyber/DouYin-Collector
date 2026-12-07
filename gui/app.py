"""主窗口：外壳 + 导航 + 线程调度。

线程模型（GUI 最容易出问题的地方，这里说明白）：

* 所有耗时动作（扫码登录、抓取）都跑在 **后台线程** 里，主线程只负责画面；
* 后台线程**绝不直接碰控件** —— Tk 不是线程安全的，跨线程改控件会随机崩或者卡死。
  它们只往 :attr:`DouyinApp.events` 这个队列里塞消息，主线程每 80ms 取一次；
* 浏览器同一时刻只允许一个任务用（同一个 Profile 不能被两个进程/线程打开），
  所以登录和抓取之间用 ``self.busy`` 互斥。
"""

from __future__ import annotations

import queue
import sys
import threading
import traceback
from pathlib import Path
from typing import Optional

import tkinter as tk
from tkinter import messagebox

from gui import theme

from utils import config_store

_INITIAL_SETTINGS = config_store.load()
theme.set_mode(_INITIAL_SETTINGS.get("theme", "dark"))

from config import setting
from core.login import LoginError, login_status, scan_login
from gui.pages.chat_page import ChatPage
from gui.pages.crawl_page import CrawlPage
from gui.pages.settings_page import SettingsPage
from gui.pages.transcribe_page import TranscribePage
from gui.theme import BG, CARD, FONT_SMALL, SIDEBAR, TEXT, TEXT_DIM, TEXT_MUTED
from gui.widgets import FlatButton, NavItem, StatusPill, sc
from services.blogger.job import CrawlJob, CrawlOptions, CrawlOutcome
from services.blogger.search import UserHit, UserSearcher
from services.chat.service import ChatService
from services.comment.job import CommentJob, CommentOptions, CommentOutcome
from services.transcribe.service import MODEL_DIR, TranscribeOptions, TranscribeService
from services.transcribe.store import TranscriptStore
from utils.logger import get_logger

log = get_logger("douyin_gui")

APP_TITLE = "抖音数据采集"
APP_VERSION = "1.5.0"


def _level_of(text: str) -> str:
    """按文案里的符号给日志上色。约定：✅ 绿、⚠️ 黄、❌/⛔ 红。"""
    if "⛔" in text or "❌" in text:
        return "error"
    if "⚠️" in text:
        return "warn"
    if "✅" in text:
        return "ok"
    return "info"


class DouyinApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()

        dpi_scale = theme.setup_dpi(self)
        # 设计尺寸是 1320x780。高分屏（150%）上直接乘 DPI 系数，窗口会比屏幕还高
        # 100 多像素：底部的表格滚动条、按钮被裁到屏幕外，看起来就是
        # "滚动条滚不动""点了没反应"。所以先算屏幕放得下多大的倍数，再取小。
        screen_w, screen_h = self.winfo_screenwidth(), self.winfo_screenheight()
        fit = min((screen_w - 80) / 1320.0, (screen_h - 120) / 780.0)
        theme.set_scale(max(0.85, min(dpi_scale, fit)))
        self.style = theme.apply_theme(self)

        self.title(f"{APP_TITLE}  v{APP_VERSION}")
        self.configure(bg=BG)
        width = min(int(1320 * theme._SCALE), screen_w - 40)
        height = min(int(780 * theme._SCALE), screen_h - 80)
        left = max(0, (screen_w - width) // 2)
        top = max(20, (screen_h - height) // 2)
        self.geometry(f"{width}x{height}+{left}+{top}")
        self.minsize(min(int(1100 * theme._SCALE), screen_w - 40),
                     min(int(700 * theme._SCALE), screen_h - 80))

        #: 后台线程 → 主线程的消息队列
        self.events: "queue.Queue[tuple]" = queue.Queue()
        #: 用户偏好（请求间隔、每页条数…），改了就落盘
        self.settings = dict(_INITIAL_SETTINGS)
        #: 浏览器互斥：登录和抓取不能同时开
        self.busy = False
        self.stop_event = threading.Event()
        self.running: Optional[str] = None  # "login" / "crawl" / "comments" / "search"
        self.last_outcome: Optional[CrawlOutcome] = None
        self.last_comment_outcome: Optional[CommentOutcome] = None
        #: 搜索完成后把结果交给它（采集页传进来的回调）
        self._search_callback = None
        self.login_state = login_status()

        self._nav_items: dict[str, NavItem] = {}
        self._pages: dict[str, tk.Frame] = {}
        # 转写缓存与问答服务：页面和后台线程共用同一份（都是本地文件/SQLite）
        self.transcript_store = TranscriptStore()
        self.chat_service = ChatService(transcript_store=self.transcript_store)

        self._build_sidebar()
        self._build_body()
        self.open_crawl("blogger")

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(80, self._pump_events)
        self.refresh_login_badge()

    # ------------------------------------------------------------------ 外壳

    def _build_sidebar(self) -> None:
        bar = tk.Frame(self, bg=SIDEBAR, width=int(184 * theme._SCALE))
        bar.pack(side="left", fill="y")
        bar.pack_propagate(False)

        brand = tk.Frame(bar, bg=SIDEBAR)
        brand.pack(fill="x", padx=int(18 * theme._SCALE), pady=(int(22 * theme._SCALE), int(18 * theme._SCALE)))

        logo = tk.Canvas(brand, width=int(30 * theme._SCALE), height=int(30 * theme._SCALE),
                         bg=SIDEBAR, highlightthickness=0, bd=0)
        logo.pack(side="left")
        size = int(30 * theme._SCALE)
        logo.create_oval(0, 0, size, size, fill=theme.RED, outline=theme.RED)
        # 一个音符的简化符号，比放图片省事且不失辨识度
        logo.create_text(size / 2, size / 2 - int(1 * theme._SCALE), text="♪",
                         fill="white", font=("Segoe UI Symbol", int(15 * theme._SCALE)))

        text_box = tk.Frame(brand, bg=SIDEBAR)
        text_box.pack(side="left", padx=(int(10 * theme._SCALE), 0))
        tk.Label(text_box, text="抖音采集", bg=SIDEBAR, fg=TEXT,
                 font=theme.FONT_H2, anchor="w").pack(anchor="w")
        tk.Label(text_box, text=f"作品 / 搜索 / 评论 v{APP_VERSION}", bg=SIDEBAR, fg=TEXT_MUTED,
                 font=theme.FONT_TINY, anchor="w").pack(anchor="w")

        nav = tk.Frame(bar, bg=SIDEBAR)
        nav.pack(fill="x", pady=(int(8 * theme._SCALE), 0))

        for key, label, glyph in (
            ("blogger", "博主作品", "◎"),
            ("search", "搜索", "⌕"),
            ("comment", "评论", "▤"),
            ("download", "视频下载", "⬇"),
            ("transcribe", "音频转写", "✎"),
            ("chat", "问答", "❝"),
            ("settings", "设置", "⚙"),
        ):
            if key == "settings":
                command = lambda: self._select("settings")
            elif key in ("transcribe", "chat"):
                command = lambda page_key=key: self._select(page_key)
            else:
                command = lambda mode=key: self.open_crawl(mode)
            item = NavItem(nav, label, glyph, command)
            item.pack(fill="x", padx=int(10 * theme._SCALE), pady=int(2 * theme._SCALE))
            self._nav_items[key] = item

        # 底部登录卡片
        bottom = tk.Frame(bar, bg=SIDEBAR)
        bottom.pack(side="bottom", fill="x", padx=int(14 * theme._SCALE),
                    pady=int(16 * theme._SCALE))

        card = tk.Frame(bottom, bg=theme.CARD_ALT)
        card.pack(fill="x")
        inner = tk.Frame(card, bg=theme.CARD_ALT)
        inner.pack(fill="x", padx=int(12 * theme._SCALE), pady=int(11 * theme._SCALE))

        tk.Label(inner, text="登录状态", bg=theme.CARD_ALT, fg=TEXT_MUTED,
                 font=theme.FONT_TINY, anchor="w").pack(fill="x")
        self.login_pill = StatusPill(inner, "未登录", tone="muted", bg=theme.CARD_ALT)
        self.login_pill.pack(anchor="w", pady=(int(6 * theme._SCALE), int(8 * theme._SCALE)))

        self.login_button = FlatButton(
            inner, "扫码登录", self.start_login, variant="primary",
            width=150, height=34, bg=theme.CARD_ALT,
        )
        self.login_button.pack(fill="x")

        self.login_hint = tk.Label(
            inner, text="", bg=theme.CARD_ALT, fg=TEXT_MUTED, font=theme.FONT_TINY,
            anchor="w", wraplength=int(160 * theme._SCALE), justify="left",
        )
        self.login_hint.pack(fill="x", pady=(int(6 * theme._SCALE), 0))

    def _build_body(self) -> None:
        container = tk.Frame(self, bg=BG)
        container.pack(side="left", fill="both", expand=True)

        header = tk.Frame(container, bg=BG, height=int(52 * theme._SCALE))
        header.pack(fill="x", padx=int(24 * theme._SCALE), pady=(int(14 * theme._SCALE), 0))
        header.pack_propagate(False)

        self.page_title = tk.Label(header, text="采集", bg=BG, fg=TEXT,
                                   font=theme.FONT_H1, anchor="w")
        self.page_title.pack(side="left", pady=(int(6 * theme._SCALE), 0))

        self.sign_pill = StatusPill(header, "签名通道 就绪", tone="ok", bg=BG)
        self.sign_pill.pack(side="right", pady=(int(6 * theme._SCALE), 0),
                            padx=(int(8 * theme._SCALE), 0))
        self.session_pill = StatusPill(header, "未登录", tone="muted", bg=BG)
        self.session_pill.pack(side="right", pady=(int(6 * theme._SCALE), 0))

        self.theme_button = FlatButton(
            header,
            "浅色模式" if theme._THEME_MODE == "dark" else "深色模式",
            self.toggle_theme,
            variant="subtle", width=88, height=30, bg=BG, font=FONT_SMALL,
        )
        self.theme_button.pack(side="right", pady=(int(4 * theme._SCALE), 0),
                               padx=(0, int(10 * theme._SCALE)))

        self._body = tk.Frame(container, bg=BG)
        self._body.pack(fill="both", expand=True, padx=int(24 * theme._SCALE),
                        pady=(int(10 * theme._SCALE), int(18 * theme._SCALE)))

        self._pages["crawl"] = CrawlPage(self._body, self)
        self.result_page = self._pages["crawl"].result_page
        self._pages["settings"] = SettingsPage(self._body, self)
        self.transcribe_page = TranscribePage(self._body, self)
        self._pages["transcribe"] = self.transcribe_page
        self.chat_page = ChatPage(self._body, self)
        self._pages["chat"] = self.chat_page
        for page in self._pages.values():
            page.place(relx=0, rely=0, relwidth=1, relheight=1)

    def _select(self, key: str) -> None:
        crawl_page = self._pages.get("crawl")
        nav_key = crawl_page.mode if key == "crawl" and crawl_page is not None else key
        for name, item in self._nav_items.items():
            item.set_active(name == nav_key)
        for name, page in self._pages.items():
            if name == key:
                page.lift()
        if key == "crawl":
            title = crawl_page.page_title() if crawl_page is not None else "采集"
        else:
            title = {"settings": "设置", "transcribe": "音频转写", "chat": "问答"}.get(key, "")
        self.page_title.configure(text=title)

    # ------------------------------------------------------------------ 导航

    def open_crawl(self, mode: str) -> None:
        """进入某个功能页：博主作品 / 搜索 / 评论 / 视频下载。

        四个功能共用 :class:`CrawlPage` 一个控件，靠 ``enter_mode`` 换形态；
        侧栏高亮和顶部标题跟着 ``mode`` 变。
        """
        page = self._pages.get("crawl")
        if page is not None:
            if page.mode != mode:
                page.enter_mode(mode)
        self._select("crawl")

    def toggle_theme(self) -> None:
        """在当前窗口内切换配色，保留位置、输入和结果。"""
        if self.busy:
            messagebox.showinfo("任务运行中", "请等当前任务结束后再切换界面颜色。")
            return
        old_colors = {name: getattr(theme, name) for name in theme.DARK}
        next_mode = "light" if theme._THEME_MODE == "dark" else "dark"
        theme.set_mode(next_mode)
        self._sync_theme_modules()
        color_map = {
            old_colors[name]: getattr(theme, name)
            for name in theme.DARK
            if old_colors[name] != getattr(theme, name)
        }

        self.settings["theme"] = next_mode
        config_store.save(self.settings)
        self.style = theme.apply_theme(self)
        self._recolor_widget_tree(self, color_map)
        # 文本区的 tag（Markdown 标题/代码/引用）不在控件属性里，要单独重设
        for page in (self.result_page, self.transcribe_page, self.chat_page):
            refresh = getattr(page, "refresh_theme", None)
            if callable(refresh):
                refresh()
        self.result_page.tree.tag_configure("odd", background=theme.CARD)
        self.result_page.tree.tag_configure("even", background=theme.CARD_ALT)
        self.theme_button.set_text("浅色模式" if next_mode == "dark" else "深色模式")
        self.update_idletasks()

    @staticmethod
    def _sync_theme_modules() -> None:
        """更新各 GUI 模块通过 ``from theme import`` 缓存下来的颜色。"""
        from gui import widgets as widget_module
        from gui.pages import chat_page, crawl_page, result_page, settings_page, transcribe_page

        modules = (
            sys.modules[__name__], widget_module, crawl_page, result_page,
            settings_page, transcribe_page, chat_page,
        )
        for module in modules:
            for name in theme.DARK:
                if name in module.__dict__:
                    module.__dict__[name] = getattr(theme, name)
        widget_module.refresh_theme_bindings()

    @classmethod
    def _recolor_widget_tree(cls, widget, color_map: dict) -> None:
        """把现有 Tk 控件和 Canvas 图元从旧调色板映射到新调色板。"""
        from gui import widgets as widget_module

        for attr in ("_bg", "_fill", "_outline"):
            value = getattr(widget, attr, None)
            if value in color_map:
                setattr(widget, attr, color_map[value])

        for option in (
            "background", "foreground", "activebackground", "activeforeground",
            "disabledforeground", "insertbackground", "selectbackground",
            "selectforeground", "highlightbackground", "highlightcolor",
        ):
            try:
                value = widget.cget(option)
                if value in color_map:
                    widget.configure(**{option: color_map[value]})
            except (tk.TclError, KeyError):
                pass

        if isinstance(widget, tk.Canvas):
            for item in widget.find_all():
                for option in ("fill", "outline"):
                    try:
                        value = widget.itemcget(item, option)
                        if value in color_map:
                            widget.itemconfigure(item, **{option: color_map[value]})
                    except tk.TclError:
                        pass

        for child in widget.winfo_children():
            cls._recolor_widget_tree(child, color_map)

        if isinstance(widget, widget_module.RoundedCard):
            widget.body.configure(bg=widget._fill)
            widget._redraw()
        elif isinstance(widget, widget_module.FlatButton):
            widget._draw()
        elif isinstance(widget, widget_module.NavItem):
            widget._paint()
        elif isinstance(widget, widget_module.StatusPill):
            widget._draw()
        elif isinstance(widget, widget_module.LogView):
            for level, color in widget_module.LogView._COLORS.items():
                widget.text.tag_configure(level, foreground=color)
            widget.text.tag_configure("dim", foreground=theme.TEXT_MUTED)
        elif isinstance(widget, widget_module.CheckBox):
            widget._sync_interaction()
            widget._draw()
        elif isinstance(widget, widget_module.Slider):
            widget._draw()
        elif isinstance(widget, widget_module.Segmented):
            widget.set(widget.get())

    # ------------------------------------------------------------------ 状态

    def refresh_login_badge(self) -> None:
        self.login_state = login_status()
        valid = self.login_state["valid"]
        nickname = self.login_state.get("nickname") or ""
        days = self.login_state.get("days_left")

        if valid:
            label = f"{nickname} 已登录" if nickname else "已登录"
            self.login_pill.set(label, "ok")
            self.session_pill.set(
                f"登录态 {days:.0f} 天" if isinstance(days, (int, float)) else "登录态有效",
                "ok",
            )
            self.login_button.set_text("重新登录")
            self.login_hint.configure(text=f"快照：{Path(self.login_state['snapshot_path']).name}")
        else:
            self.login_pill.set("未登录", "error" if self.login_state["cookie_count"] else "muted")
            self.session_pill.set("未登录", "muted")
            self.login_button.set_text("扫码登录")
            self.login_hint.configure(text=self.login_state["reason"][:40])

        crawl_page = self._pages.get("crawl")
        if crawl_page is not None:
            crawl_page.on_login_changed(self.login_state)

    def set_busy(self, busy: bool, what: str = "") -> None:
        self.busy = busy
        self.running = what if busy else None
        state = "disabled" if busy else "normal"
        self.login_button.set_enabled(not busy)
        self.theme_button.set_enabled(not busy)
        crawl_page = self._pages.get("crawl")
        if crawl_page is not None:
            crawl_page.set_running(busy, what)

    # ------------------------------------------------------------------ 登录

    def start_login(self, force: bool = True) -> None:
        if self.busy:
            messagebox.showinfo("稍等", "当前有任务在跑，等它结束再登录。")
            return
        self.set_busy(True, "login")
        crawl_page = self._pages.get("crawl")
        if crawl_page is not None:
            crawl_page.reset_progress()
        threading.Thread(target=self._login_worker, args=(force,), daemon=True).start()

    def _login_worker(self, force: bool) -> None:
        try:
            meta = scan_login(
                timeout=setting.LOGIN_TIMEOUT_S,
                on_event=self._bridge_event,
            )
            self.events.put(("login_ok", meta))
        except LoginError as exc:
            self.events.put(("login_err", exc.message))
        except Exception as exc:  # noqa: BLE001
            self.events.put(("login_err", f"{type(exc).__name__}: {exc}"))
            log.exception("登录异常")

    # ------------------------------------------------------------------ 任务

    def start_task(
        self,
        crawl: Optional[CrawlOptions],
        comments: Optional[CommentOptions] = None,
    ) -> None:
        """启动一次任务。

        作品和评论可以**串着跑**：博主模式勾了「评论」时就是这样 —— 先抓作品，
        再用刚抓到的作品 ID 接着抓评论，用户只点一次。
        """
        if self.busy:
            return
        if crawl is None and comments is None:
            return
        if not self.login_state["valid"]:
            if not messagebox.askyesno("还没登录", "还没有可用的登录态。现在去扫码登录？"):
                return
            self.start_login()
            return

        what = "crawl" if crawl is not None else "comments"
        self.set_busy(True, what)
        self.stop_event.clear()
        crawl_page = self._pages.get("crawl")
        if crawl_page is not None:
            crawl_page.reset_progress()
        threading.Thread(
            target=self._task_worker, args=(crawl, comments), daemon=True
        ).start()

    def start_crawl(self, options: CrawlOptions) -> None:
        """兼容只抓作品的旧入口（命令行工具和历史脚本在用）。"""
        self.start_task(options, None)

    def stop_crawl(self) -> None:
        self.stop_event.set()
        self.log_gui("正在停止…（当前请求发完之后停）", "warn")

    def _task_worker(self, crawl, comments) -> None:
        outcome: Optional[CrawlOutcome] = None
        try:
            if crawl is not None:
                outcome = CrawlJob(
                    crawl,
                    on_event=self._bridge_event,
                    on_page=lambda page, total: self.events.put(("page", page, total)),
                    should_stop=self.stop_event.is_set,
                ).run()
                # 后面还有评论任务时先别放开 busy，界面上要继续显示"运行中"
                self.events.put(("crawl_done", outcome, comments is not None))

            if comments is None:
                return

            # 博主模式：评论任务的 ID 由刚抓到的作品补上
            if not comments.video_ids:
                if outcome is None or not outcome.videos:
                    self.events.put(("comment_done", CommentOutcome(
                        error="没有可抓评论的作品（作品抓取失败或为空）。")))
                    return
                comments.video_ids = [v.aweme_id for v in outcome.videos]
                comments.titles = {v.aweme_id: v.desc for v in outcome.videos}
                if outcome.profile is not None:
                    comments.folder = outcome.profile.nickname or ""
                    # 评论落到这个博主自己的目录下，而不是所有评论都挤在「抖音评论」里
                    from services.blogger.table_store import safe_name
                    from utils.paths import EXPORT_DIR

                    comments.export_root = (
                        EXPORT_DIR / safe_name(outcome.profile.nickname or "抖音博主") / "评论"
                    )
                comments.origin = "blogger"

            if self.stop_event.is_set():
                return

            cout = CommentJob(
                comments,
                on_event=self._bridge_event,
                on_video=lambda i, t, a, c: self.events.put(("comment_video", i, t, a, c)),
                should_stop=self.stop_event.is_set,
            ).run()
            self.events.put(("comment_done", cout))

        except Exception as exc:  # noqa: BLE001
            log.exception("任务线程异常")
            if crawl is not None and outcome is None:
                self.events.put(
                    ("crawl_done", CrawlOutcome(error=f"{type(exc).__name__}: {exc}"), False)
                )
            else:
                self.events.put(
                    ("comment_done", CommentOutcome(error=f"{type(exc).__name__}: {exc}"))
                )
            self.events.put(("log", traceback.format_exc(), "error"))

    # ------------------------------------------------------------------ 搜索

    def search_blogger(self, keyword: str, on_hit=None) -> None:
        """按抖音号/昵称搜博主。结果回到主线程再由用户挑。"""
        if self.busy:
            self.log_gui("⚠️ 当前有任务在跑，等它结束再搜索", "warn")
            if on_hit is not None:
                on_hit(None)
            return
        self._search_callback = on_hit
        self.set_busy(True, "search")
        threading.Thread(target=self._search_worker, args=(keyword,), daemon=True).start()

    def _search_worker(self, keyword: str) -> None:
        session = None
        try:
            from core.api import DouyinApi
            from core.browser import launch

            self.events.put(("log", f"搜索博主：{keyword}", "step"))
            session = launch(headless=True)
            api = DouyinApi(
                session, on_event=self._bridge_event
            )
            api.open_home()
            hits: list = UserSearcher(api).search(keyword, limit=8)
            self.events.put(("search_done", hits, ""))
        except Exception as exc:  # noqa: BLE001
            log.exception("搜索异常")
            self.events.put(("search_done", [], f"{type(exc).__name__}: {exc}"))
        finally:
            if session is not None:
                session.close()

    def _on_search_done(self, hits: list, error: str) -> None:
        self.set_busy(False)
        callback = self._search_callback
        self._search_callback = None

        if error:
            self.log_gui(f"⛔ 搜索失败：{error}", "error")
            if callback is not None:
                callback(None)
            return
        if not hits:
            self.log_gui("⚠️ 没搜到博主，换个抖音号或直接粘主页链接", "warn")
            if callback is not None:
                callback(None)
            return

        hit = hits[0] if len(hits) == 1 else self._choose_hit(hits)
        if hit is not None:
            self.log_gui(f"✅ 搜到：{hit.nickname}（抖音号 {hit.unique_id or '—'}）", "ok")
        if callback is not None:
            callback(hit)

    def _choose_hit(self, hits: list) -> Optional[UserHit]:
        """多个搜索结果时让用户挑一个。用模态小窗，不引系统对话框。"""
        win = tk.Toplevel(self)
        win.title("选择博主")
        win.configure(bg=BG)
        win.transient(self)
        win.resizable(False, False)
        win.grab_set()

        chosen = {"hit": None}
        tk.Label(win, text="搜到多个博主，点一个继续：", bg=BG, fg=TEXT,
                 font=FONT_SMALL).pack(anchor="w", padx=sc(16), pady=(sc(14), sc(8)))

        for hit in hits:
            row = tk.Frame(win, bg=CARD, cursor="hand2")
            row.pack(fill="x", padx=sc(16), pady=sc(2))
            label = tk.Label(row, text=hit.title, bg=CARD, fg=TEXT, font=FONT_SMALL,
                             anchor="w", justify="left", wraplength=sc(430))
            label.pack(fill="x", padx=sc(10), pady=sc(8))

            def pick(_event=None, h=hit):
                chosen["hit"] = h
                win.destroy()

            for widget in (row, label):
                widget.bind("<Button-1>", pick)
                widget.bind("<Enter>", lambda _e, r=row: r.configure(bg=theme.CARD_ALT))
                widget.bind("<Leave>", lambda _e, r=row: r.configure(bg=CARD))

        FlatButton(win, "取消", win.destroy, variant="subtle",
                   width=80, height=32, bg=BG).pack(pady=(sc(12), sc(14)))
        self.wait_window(win)
        return chosen["hit"]

    # ------------------------------------------------------------------ 关键词搜索

    def search_keyword(
        self,
        keyword: str,
        mode: str = "general",
        fmt: str = "csv",
        *,
        filters=None,
        download: bool = False,
        comments: bool = False,
        commenters: bool = False,
        comment_limit: int = 50,
    ) -> None:
        """搜索入口：综合 / 视频（后端仍支持 user / live，CLI 在用）。

        搜索本身很快，紧接着可能还要下载视频、抓评论 —— 这些都是可选项，
        和博主作品那边的勾选项是同一套语义，所以这里一次跑完，
        用户不用"搜一次 → 去结果页 → 再点抓评论"来回折腾。
        """
        if self.busy:
            self.log_gui("⚠️ 当前有任务在跑，等它结束再搜索", "warn")
            return
        self.set_busy(True, "search")
        threading.Thread(
            target=self._keyword_worker,
            args=(keyword, mode, fmt),
            kwargs={
                "filters": filters,
                "download": download,
                "comments": comments,
                "commenters": commenters,
                "comment_limit": comment_limit,
            },
            daemon=True,
        ).start()

    def _keyword_worker(
        self,
        keyword: str,
        mode: str,
        fmt: str,
        *,
        filters=None,
        download: bool = False,
        comments: bool = False,
        commenters: bool = False,
        comment_limit: int = 50,
    ) -> None:
        session = None
        try:
            from core.api import DouyinApi
            from core.browser import launch
            from services.blogger.table_store import export as export_table, safe_name
            from services.search import SearchService
            from utils.paths import EXPORT_DIR

            label = {"general": "综合", "video": "视频", "user": "用户", "live": "直播"}.get(mode, mode)
            limit = int(self.settings.get("search_limit", 100))
            self._bridge_event(f"搜索（{label}）：{keyword}")
            if filters is not None and filters.active():
                self._bridge_event(f"筛选条件：{filters.describe()}（服务端筛选）")
            self._bridge_event(f"最多导出 {limit} 条（搜索页「导出上限」可改；翻页很便宜，想抓全就调大）")
            session = launch(headless=True)
            api = DouyinApi(
                session, on_event=self._bridge_event
            )
            api.open_home()
            bundle = SearchService(api).search(
                keyword, mode, limit=limit, filters=filters,
                on_event=self._bridge_event,
            )
            fetched = bundle.candidates or len(bundle.videos)
            if fetched > len(bundle.videos):
                self._bridge_event(
                    f"抓到 {fetched} 条，按上限 {limit} 条导出 {len(bundle.videos)} 条"
                    f"（想全要就把「导出上限」调大）"
                )
            else:
                self._bridge_event(f"抓到 {fetched} 条，全部导出")

            folder = EXPORT_DIR / f"搜索_{safe_name(keyword)}"
            outcome: Optional[CrawlOutcome] = None
            if bundle.videos:
                # 搜索结果本身就是完整的作品对象，直接导出，不用再逐条打详情接口
                from datetime import datetime

                suffix = {"csv": "csv", "excel": "xlsx", "json": "json"}.get(fmt, "csv")
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                path = export_table(
                    bundle.videos, None, fmt=fmt, out_dir=folder,
                    filename=f"搜索_{safe_name(keyword)}_{stamp}.{suffix}",
                )
                outcome = CrawlOutcome(
                    ok=True, keyword=keyword, videos=bundle.videos,
                    pages=bundle.pages, export_path=path, api_summary=api.summary(),
                )
            else:
                # 一条都没有（筛选太苛刻 / 被风控拦下，日志里已经说清楚了）：
                # 仍然给结果页一个"空结果"，否则右侧看着像什么都没发生
                outcome = CrawlOutcome(
                    ok=True, keyword=keyword, videos=[], pages=bundle.pages,
                    api_summary=api.summary(),
                )

            # 更重的两步（下载 / 评论）先别做，让界面先把表格显示出来
            more = bool(bundle.videos and (download or comments))
            self.events.put(("search_result", bundle, outcome, more))

            # 先把搜索用的浏览器关掉：下载和评论各自会开自己的浏览器，
            # 三个 Chrome 同时开着既慢又容易触发风控。
            if session is not None:
                session.close()
                session = None

            try:
                if bundle.videos and download and outcome is not None:
                    done, failed, out_dir = self._download_search_videos(bundle.videos, folder)
                    outcome.downloaded = done
                    outcome.download_failed = failed
                    outcome.download_dir = out_dir

                if bundle.videos and comments and outcome is not None:
                    self._comments_after_search(
                        [v.aweme_id for v in bundle.videos],
                        {v.aweme_id: v.desc for v in bundle.videos},
                        folder, fmt, commenters, comment_limit,
                    )
            except Exception as exc:  # noqa: BLE001 —— 后续步骤失败不该卡住界面
                log.exception("搜索后续步骤异常")
                self.events.put((
                    "log", f"⛔ 后续步骤失败：{type(exc).__name__}: {exc}", "error",
                ))
            finally:
                # 无论后面几步成不成，都要放行界面（否则按钮一直是灰的）
                self.events.put(("search_all_done", outcome))
        except Exception as exc:  # noqa: BLE001
            log.exception("搜索异常")
            self.events.put(("search_result", None, f"{type(exc).__name__}: {exc}", False))
        finally:
            if session is not None:
                session.close()

    def _download_search_videos(self, videos, folder) -> tuple:
        """搜索结果的视频下载：放到 ``搜索_<词>/视频``，和博主那套一致。"""
        from services.blogger.downloader import VideoDownloader

        out_dir = folder / "视频"
        self.events.put(("log", f"开始下载 {len(videos)} 个视频 → {out_dir}", "step"))
        try:
            from core.login import cookie_dict

            cookies = cookie_dict()
        except Exception:  # noqa: BLE001
            cookies = {}
        downloader = VideoDownloader(
            out_dir, cookies=cookies, concurrency=2,
            on_event=self._bridge_event,
            on_progress=lambda done, total: self.events.put(
                ("log", f"下载进度：{done}/{total}", "info")),
            should_stop=self.stop_event.is_set,
        )
        report = downloader.download(list(videos))
        self.events.put((
            "log",
            f"🎬 视频下载完成：成功 {report.ok} 个，失败 {len(report.failed)} 个 → {out_dir}",
            "ok" if report.ok else "warn",
        ))
        return report.ok, len(report.failed), out_dir

    def _comments_after_search(self, ids, titles, folder, fmt, commenters, comment_limit) -> None:
        """搜索完接着抓评论：落到 ``搜索_<词>/评论``，结果页自动切到评论页签。"""
        if self.stop_event.is_set():
            return
        options = CommentOptions(
            video_ids=list(ids),
            titles=dict(titles),
            per_video_limit=int(comment_limit or 0),
            include_commenters=bool(commenters),
            fmt=fmt,
            headless=bool(self.settings.get("headless", True)),
            min_interval=float(self.settings.get("min_interval", 1.2)),
            export_root=folder / "评论",
            origin="search",
        )
        cout = CommentJob(
            options,
            on_event=self._bridge_event,
            on_video=lambda i, t, a, c: self.events.put(("comment_video", i, t, a, c)),
            should_stop=self.stop_event.is_set,
        ).run()
        self.events.put(("comment_done", cout))

    # ------------------------------------------------------------------ 单视频下载

    def start_download(self, aweme_id: str) -> None:
        """单条视频下载（功能列表里的「视频下载」）。"""
        if self.busy:
            self.log_gui("⚠️ 当前有任务在跑，等它结束再下载", "warn")
            return
        if not self.login_state["valid"]:
            if not messagebox.askyesno("还没登录", "还没有可用的登录态。现在去扫码登录？"):
                return
            self.start_login()
            return
        self.set_busy(True, "download")
        self.stop_event.clear()
        task = threading.Thread(target=self._download_worker, args=(aweme_id,), daemon=True)
        task.start()

    def start_download_url(self, url: str, title: str = '') -> None:
        """直接给一条 mp4 直链下载：不查详情、不用登录、不开浏览器。"""
        if self.busy:
            self.log_gui("⚠️ 当前有任务在跑，等它结束再下载", "warn")
            return
        self.set_busy(True, "download")
        self.stop_event.clear()
        threading.Thread(
            target=self._download_url_worker, args=(url, title), daemon=True
        ).start()

    def _download_url_worker(self, url: str, title: str) -> None:
        try:
            from services.download import DownloadOptions, VideoDownloadJob

            self.events.put(("log", "直链下载（不启动浏览器）", "step"))
            outcome = VideoDownloadJob(
                DownloadOptions(url=url, title=title), on_event=self._bridge_event,
            ).run()
            self.events.put(("download_done", outcome))
        except Exception as exc:  # noqa: BLE001
            log.exception("直链下载异常")
            self.events.put(("download_done", None, f"{type(exc).__name__}: {exc}"))

    def _download_worker(self, aweme_id: str) -> None:
        try:
            from services.download import DownloadOptions, VideoDownloadJob

            self.events.put(("log", f"下载视频：{aweme_id}", "step"))
            outcome = VideoDownloadJob(
                DownloadOptions(
                    aweme_id=aweme_id,
                    headless=bool(self.settings.get("headless", True)),
                    min_interval=float(self.settings.get("min_interval", 1.2)),
                ),
                on_event=self._bridge_event,
            ).run()
            self.events.put(("download_done", outcome))
        except Exception as exc:  # noqa: BLE001
            log.exception("下载异常")
            self.events.put(("download_done", None, f"{type(exc).__name__}: {exc}"))

    def start_download_batch(self, aweme_ids: list) -> None:
        """批量下载：一个文件里的几十上百条，一次浏览器下完。"""
        if self.busy:
            self.log_gui("⚠️ 当前有任务在跑，等它结束再下载", "warn")
            return
        if not self.login_state["valid"]:
            if not messagebox.askyesno("还没登录", "还没有可用的登录态。现在去扫码登录？"):
                return
            self.start_login()
            return
        self.set_busy(True, "download")
        self.stop_event.clear()
        task = threading.Thread(
            target=self._download_batch_worker, args=(list(aweme_ids),), daemon=True
        )
        task.start()

    def _download_batch_worker(self, aweme_ids: list) -> None:
        try:
            from services.download.batch import BatchDownloadJob

            self._bridge_event(f"批量下载：{len(aweme_ids)} 条")
            report = BatchDownloadJob(
                aweme_ids,
                headless=bool(self.settings.get("headless", True)),
                min_interval=float(self.settings.get("min_interval", 1.2)),
                on_event=self._bridge_event,
                on_item=lambda index, total, aweme_id: self.events.put(
                    ("download_progress", index, total, aweme_id)
                ),
            ).run()
            self.events.put(("download_batch_done", report))
        except Exception as exc:  # noqa: BLE001
            log.exception("批量下载异常")
            self.events.put(("download_batch_done", None, f"{type(exc).__name__}: {exc}"))

    def _on_download_batch_done(self, report, error: str = "") -> None:
        self.set_busy(False)
        page = self._pages.get("crawl")
        if error or report is None:
            message = error or "批量下载失败"
            self.log_gui(f"⛔ 批量下载失败：{message}", "error")
            messagebox.showwarning("批量下载失败", str(message)[:500])
            return

        failed = report.failed
        self.log_gui(
            f"📦 批量下载：成功 {report.ok} · 复用 {report.skipped} · 失败 {len(failed)}"
            f"（共 {report.total} 条，用时 {report.elapsed_s:.0f} 秒）",
            "ok" if not failed else "warn",
        )
        if report.out_dir is not None:
            self.log_gui(f"📁 {report.out_dir}", "muted")
        if failed:
            preview = "；".join(
                f"{item.aweme_id}（{item.error[:40]}）" for item in failed[:5]
            )
            self.log_gui(f"⚠️ 失败的几条：{preview}", "warn")
        if page is not None:
            page.action_hint.configure(
                text=f"下载完成：成功 {report.ok} · 复用 {report.skipped} · 失败 {len(failed)}"
            )
            page.link_hint.configure(
                text=f"✅ 已下到 {report.out_dir}" if report.out_dir else "✅ 下载完成",
                fg=theme.GREEN,
            )
            if hasattr(page, "reset_progress"):
                page.reset_progress()
        if report.error:
            self.log_gui(f"⚠️ {report.error}", "warn")

    def _on_download_done(self, outcome, error: str = "") -> None:
        self.set_busy(False)
        page = self._pages.get("crawl")
        if error or outcome is None or not outcome.ok:
            message = error or (outcome.error if outcome is not None else "下载失败")
            self.log_gui(f"⛔ 下载失败：{message}", "error")
            messagebox.showwarning("下载失败", str(message)[:500])
            return
        self.log_gui(f"✅ 已下载：{outcome.path}（{outcome.size / 1024 / 1024:.1f} MB）", "ok")
        if page is not None:
            # 右侧换成下载卡片：文件名 / 大小 / 评论总数 / 打开所在文件夹
            page.show_download(outcome)
            page.link_hint.configure(
                text=f"✅ 已保存：{outcome.path}（{outcome.size / 1024 / 1024:.1f} MB）",
                fg=theme.GREEN,
            )
            page.action_hint.configure(
                text=f"这条视频服务端统计共 {outcome.comment_count:,} 条评论"
                if outcome.comment_count else "下载完成"
            )

    def _on_search_result(self, bundle, outcome, more: bool = False) -> None:
        self.after(120, self.refresh_trans_meta)
        if not more:
            self.set_busy(False)
        if isinstance(outcome, str):
            self.log_gui(f"⛔ 搜索失败：{outcome}", "error")
            messagebox.showwarning("搜索失败", outcome[:400])
            return
        if bundle is None:
            return

        self.log_gui(f"🔍 「{bundle.keyword}」：{bundle.summary()}", "ok")
        if bundle.error:
            self.log_gui(f"⚠️ {bundle.error}", "warn")
        if outcome is not None and bundle.filters.active():
            # 结果页副标题也写上筛选情况：不然用户以为"只搜到 9 条"
            if bundle.filter_empty:
                outcome.note = f"筛选「{bundle.filters.describe()}」：一条都没有"
            else:
                outcome.note = (f"筛选 {bundle.filters.describe()}"
                                f"（服务端筛出 {len(bundle.videos)} 条）")

        if bundle.mode == "live":
            self._show_lives(bundle.lives)
            return

        if bundle.users and not bundle.videos:
            # 用户页签：挑一个 → 进「博主作品」页并填好 sec_uid，接着就能抓全部作品
            hit = bundle.users[0] if len(bundle.users) == 1 else self._choose_hit(bundle.users)
            if hit is None:
                return
            self._use_blogger(hit)
            return

        # 综合 / 视频：结果塞进结果页，导出的文件已经在后台写好了
        if outcome is not None:
            self.last_outcome = outcome
            self.result_page.set_outcome(outcome)
            self.result_page.show_tab("post")
            if outcome.export_path:
                self.log_gui(f"📁 已导出：{outcome.export_path}", "ok")
        elif bundle.users:
            hit = bundle.users[0] if len(bundle.users) == 1 else self._choose_hit(bundle.users)
            if hit is not None:
                self._use_blogger(hit)

    def _use_blogger(self, hit) -> None:
        """搜索结果里选中一个博主：进「博主作品」页，把链接和 sec_uid 填好。"""
        self.open_crawl("blogger")
        page = self._pages.get("crawl")
        if page is None:
            return
        page.link_entry.set(hit.sec_uid)
        page._sec_uid = hit.sec_uid
        page.link_hint.configure(
            text=f"✅ 已选中：{hit.nickname}（抖音号 {hit.unique_id or '—'}）"
                 f" 粉丝 {hit.follower_count:,}，点「开始抓取」抓它的作品",
            fg=theme.GREEN,
        )

    def _show_lives(self, lives: list) -> None:
        """直播间只能看不能抓 —— 列出来，双击打开直播间。"""
        import webbrowser

        win = tk.Toplevel(self)
        win.title(f"直播间（{len(lives)} 个）")
        win.configure(bg=BG)
        win.transient(self)
        win.grab_set()

        tk.Label(
            win, text="搜索结果里的直播间（双击打开）。直播没有可下载的作品，所以这里只展示。",
            bg=BG, fg=TEXT_DIM, font=FONT_SMALL,
        ).pack(anchor="w", padx=sc(16), pady=(sc(14), sc(8)))

        if not lives:
            tk.Label(win, text="没有正在直播的直播间。", bg=BG, fg=TEXT_MUTED,
                     font=FONT_SMALL).pack(padx=sc(16), pady=sc(10))
        for live in lives[:30]:
            row = tk.Frame(win, bg=CARD, cursor="hand2")
            row.pack(fill="x", padx=sc(16), pady=sc(2))
            text = (f"{live.title or '（无标题）'}    {live.nickname}"
                    f"    {live.user_count:,} 人在线")
            label = tk.Label(row, text=text, bg=CARD, fg=TEXT, font=FONT_SMALL,
                             anchor="w", justify="left", wraplength=sc(520))
            label.pack(fill="x", padx=sc(10), pady=sc(8))

            def open_live(_event=None, url=live.url):
                if url:
                    webbrowser.open(url)

            for widget in (row, label):
                widget.bind("<Double-Button-1>", open_live)

        FlatButton(win, "关闭", win.destroy, variant="subtle",
                   width=80, height=32, bg=BG).pack(pady=(sc(12), sc(14)))

    # ------------------------------------------------------------------ 事件泵

    def _bridge_event(self, text: str) -> None:
        """后台线程的一条进度：**同时**写进 logs 文件和控制台，再送到界面。

        以前这里只塞界面队列，翻 logs 文件只看得到"浏览器已启动"，
        根本不知道抓了几页、每页多少条 —— 出问题没法查。"""
        log.info(text)
        self.events.put(("log", text, _level_of(text)))

    def log_gui(self, text: str, level: str = "info") -> None:
        crawl_page = self._pages.get("crawl")
        if crawl_page is not None:
            crawl_page.log(text, level)

    def _pump_events(self) -> None:
        try:
            while True:
                event = self.events.get_nowait()
                kind = event[0]
                if kind == "log":
                    self.log_gui(event[1], event[2])
                elif kind == "page":
                    page = self._pages.get("crawl")
                    if page is not None:
                        page.on_page(event[1], event[2])
                elif kind == "comment_video":
                    page = self._pages.get("crawl")
                    if page is not None:
                        page.on_comment_video(event[1], event[2], event[3], event[4])
                elif kind == "login_ok":
                    meta = event[1]
                    self.log_gui(f"✅ 登录成功：{meta.get('nickname') or '已获取登录态'}", "ok")
                    self.set_busy(False)
                    self.refresh_login_badge()
                    settings_page = self._pages.get("settings")
                    if settings_page is not None:
                        settings_page.refresh_login()
                elif kind == "login_err":
                    self.log_gui(f"⛔ 登录失败：{event[1]}", "error")
                    self.set_busy(False)
                    messagebox.showerror("登录失败", str(event[1]))
                elif kind == "crawl_done":
                    follow_up = bool(event[2]) if len(event) > 2 else False
                    self._on_crawl_done(event[1], follow_up)
                elif kind == "comment_done":
                    self._on_comment_done(event[1])
                elif kind == "search_done":
                    self._on_search_done(event[1], event[2] if len(event) > 2 else "")
                elif kind == "search_result":
                    self._on_search_result(
                        event[1], event[2] if len(event) > 2 else None,
                        bool(event[3]) if len(event) > 3 else False,
                    )
                elif kind == "search_all_done":
                    # 搜索 + 下载 + 评论整条链跑完才放开界面
                    self.set_busy(False)
                    self.refresh_login_badge()
                elif kind == "download_done":
                    self._on_download_done(
                        event[1], event[2] if len(event) > 2 else ""
                    )
                elif kind == "download_batch_done":
                    self._on_download_batch_done(
                        event[1], event[2] if len(event) > 2 else ""
                    )
                elif kind == "transcribe_begin":
                    self.transcribe_page.begin(int(event[1]))
                elif kind == "transcribe_log":
                    self.transcribe_page.append_log(event[1], event[2] if len(event) > 2 else "info")
                elif kind == "transcribe_item":
                    payload = event[1]
                    self.transcribe_page.on_item(payload)
                    if payload.get("aweme_id"):
                        self.result_page.set_trans_meta(
                            payload["aweme_id"],
                            chars=int(payload.get("chars") or 0),
                            status=payload.get("status") or "",
                            summary=bool(payload.get("summary")),
                        )
                elif kind == "transcribe_done":
                    self.transcribe_page.on_done(event[1])
                    self.set_busy(False)
                elif kind == "download_progress":
                    page = self._pages.get("crawl")
                    if page is not None and len(event) >= 4:
                        page.c_page.set(f"{event[1]} / {event[2]}")
                        page.action_hint.configure(
                            text=f"正在下载第 {event[1]}/{event[2]} 条（{event[3]}）"
                        )
        except queue.Empty:
            pass
        finally:
            self.after(80, self._pump_events)

    def _on_crawl_done(self, outcome: CrawlOutcome, follow_up: bool = False) -> None:
        self.after(120, self.refresh_trans_meta)
        """作品任务结束。``follow_up`` = 后面还排着评论任务，先别放开界面。"""
        if not follow_up:
            self.set_busy(False)
        self.last_outcome = outcome
        result = self.result_page
        result.set_outcome(outcome)

        if outcome.ok:
            self.refresh_login_badge()
            if follow_up:
                crawl_page = self._pages.get("crawl")
                if crawl_page is not None:
                    crawl_page.action_hint.configure(
                        text=f"作品已抓完（{len(outcome.videos)} 条），接着抓评论…"
                    )
            elif outcome.export_path:
                result.show_tab("post")
        elif outcome.error:
            messagebox.showwarning("作品抓取未完成", outcome.error[:600])

    def _on_comment_done(self, outcome: CommentOutcome) -> None:
        self.set_busy(False)
        self.last_comment_outcome = outcome
        result = self.result_page
        result.set_comments(outcome)

        if outcome.ok:
            self.refresh_login_badge()
            self.log_gui(
                f"✅ 评论抓取完成：{len(outcome.comments)} 条 / "
                f"{len(outcome.commenters)} 个评论人", "ok"
            )
            if outcome.export_root:
                # 一条视频一个文件夹，这里直接说清去哪看，省得去"打开目录"里翻
                self.log_gui(f"📁 {outcome.export_root}（子文件夹名 = 作品 ID）", "muted")
            result.show_tab("comment")
        elif outcome.error:
            messagebox.showwarning("评论抓取未完成", outcome.error[:600])

    # ------------------------------------------------------------------ 关闭

    # ------------------------------------------------------------------ 音频转写

    def start_transcribe(
        self,
        aweme_ids,
        *,
        model: str = "",
        source: str = "",
        autosummary=None,
        keep_audio=None,
        out_root=None,
    ) -> None:
        """从结果页勾选的那几条开始转写。

        `out_root` 是这批内容属于谁（博主目录 / 搜索目录）；空 = 音频转写页独立转，
        统一落到 `data/exports/音频转写`。
        """
        ids = [str(item) for item in (aweme_ids or []) if str(item).strip()]
        if not ids:
            return
        if self.busy:
            messagebox.showinfo("稍等", "当前有任务在跑（抓取/下载），等它结束再转写。")
            return
        conf = config_store.load()
        model = model or str(conf.get("whisper_model") or "small")
        source = source or str(conf.get("audio_source") or "mp4")
        if autosummary is None:
            autosummary = bool(conf.get("transcribe_autosummary", True))
        if keep_audio is None:
            keep_audio = bool(conf.get("keep_audio", False))

        from utils.paths import EXPORT_DIR

        self.transcribe_output_dir = (
            Path(out_root) / "转写" if out_root else EXPORT_DIR / "音频转写"
        )
        self.set_busy(True, "transcribe")
        self.stop_event.clear()
        self._select("transcribe")
        self.events.put(("transcribe_begin", len(ids)))
        threading.Thread(
            target=self._transcribe_worker,
            args=(ids, model, source, bool(autosummary), bool(keep_audio), out_root),
            daemon=True,
        ).start()

    def _transcribe_worker(self, ids, model, source, autosummary, keep_audio, out_root=None) -> None:
        try:
            summarizer = self._summarizer()
            service = TranscribeService(
                store=self.transcript_store,
                summarizer=summarizer if autosummary else None,
                on_event=lambda text: self.events.put(("transcribe_log", text, _level_of(text))),
                on_item=lambda item: self.events.put(("transcribe_item", {
                    "aweme_id": item.aweme_id,
                    "title": item.title,
                    "chars": item.chars,
                    "ok": item.ok,
                    "cached": item.cached,
                    "error": item.error,
                    "status": self._trans_status(item),
                })),
                should_stop=lambda: self.stop_event.is_set(),
            )
            report = service.run(TranscribeOptions(
                aweme_ids=list(ids), model=model, audio_source=source,
                autosummary=bool(autosummary), keep_audio=bool(keep_audio),
                headless=bool(self.settings.get("headless", True)),
                min_interval=float(self.settings.get("min_interval", 1.2)),
                out_root=Path(out_root) if out_root else None,
            ))
            self.events.put(("transcribe_done", {
                "ok": report.ok, "cached": report.cached, "failed": len(report.failed),
                "elapsed": report.elapsed_s, "error": report.error,
            }))
        except Exception as exc:  # noqa: BLE001
            log.exception("转写异常")
            self.events.put(("transcribe_log", f"⛔ {type(exc).__name__}: {exc}", "error"))
            self.events.put(("transcribe_done", {"ok": 0, "cached": 0, "failed": 0,
                                                 "elapsed": 0, "error": str(exc)}))

    @staticmethod
    def _trans_status(item) -> str:
        if item.cached:
            return f"♻️ {item.chars:,} 字"
        if item.ok:
            return f"✅ {item.chars:,} 字"
        return f"❌ {(item.error or '失败')[:28]}"

    def start_transcribe_direct(self, kind: str, values, *, model: str = "",
                                autosummary: bool = False,
                                keep_audio: bool = False) -> None:
        """音频直链 / 本地文件：不开浏览器，只跑本地模型。"""
        items = [str(item) for item in (values or []) if str(item).strip()]
        if not items:
            return
        if self.busy:
            messagebox.showinfo("稍等", "当前有任务在跑，等它结束再转写。")
            return
        conf = config_store.load()
        model = model or str(conf.get("whisper_model") or "small")
        from utils.paths import EXPORT_DIR

        output_dir = EXPORT_DIR / "音频转写"
        self.transcribe_output_dir = output_dir

        self.set_busy(True, "transcribe")
        self.stop_event.clear()
        self._select("transcribe")
        self.events.put(("transcribe_begin", len(items)))

        def worker() -> None:
            try:
                from services.transcribe.direct import DirectTranscriber
                from services.transcribe.engine import create_engine

                engine = create_engine("local", model_size=model, compute="int8",
                                       download_root=MODEL_DIR)
                self.events.put(("transcribe_log", "加载模型（首次会慢一点）…", "info"))
                engine.preload()
                transcriber = DirectTranscriber(
                    engine, store=self.transcript_store,
                    summarizer=self._summarizer() if autosummary else None,
                    on_event=lambda text: self.events.put(
                        ("transcribe_log", text, _level_of(text))),
                    should_stop=lambda: self.stop_event.is_set(),
                    autosummary=autosummary,
                    out_dir=output_dir,
                    keep_audio=bool(keep_audio),
                )
                results = transcriber.run(items, kind=kind)
                for item in results:
                    self.events.put(("transcribe_item", {
                        "aweme_id": item.key, "title": item.name, "chars": item.chars,
                        "ok": item.ok, "cached": False, "error": item.error,
                        "status": (f"✅ {item.chars:,} 字" if item.ok
                                   else f"❌ {(item.error or '失败')[:28]}"),
                    }))
                ok = sum(1 for item in results if item.ok)
                self.events.put(("transcribe_done", {
                    "ok": ok, "cached": 0, "failed": len(results) - ok,
                    "elapsed": 0, "error": "",
                }))
            except Exception as exc:  # noqa: BLE001
                log.exception("独立音频转写异常")
                self.events.put(("transcribe_done", {
                    "ok": 0, "cached": 0, "failed": 0, "elapsed": 0,
                    "error": f"{type(exc).__name__}: {exc}",
                }))

        threading.Thread(target=worker, daemon=True).start()

    def stop_transcribe(self) -> None:
        self.stop_event.set()
        self.transcribe_page.append_log("⏹ 正在停止…", "warn")

    def start_summarize(self, aweme_ids) -> None:
        """只补要点，不重新转写。"""
        ids = [str(item) for item in (aweme_ids or []) if str(item).strip()]
        if not ids:
            return
        if self.busy:
            messagebox.showinfo("稍等", "当前有任务在跑，等它结束再生成要点。")
            return
        summarizer = self._summarizer()
        if summarizer is None:
            messagebox.showinfo(
                "还没配模型",
                "生成要点要调大模型：先去「问答」页配一个供应商和模型，再回来点。",
            )
            return
        self.set_busy(True, "summarize")
        self._select("transcribe")
        self.events.put(("transcribe_begin", len(ids)))

        def worker() -> None:
            ok = failed = 0
            for index, aweme_id in enumerate(ids, start=1):
                if self.stop_event.is_set():
                    self.events.put(("transcribe_log", "⏹ 已停止", "warn"))
                    break
                transcript = self.transcript_store.load(aweme_id)
                if transcript is None:
                    self.events.put(("transcribe_log", f"[{index}/{len(ids)}] {aweme_id} 没转写，跳过", "warn"))
                    failed += 1
                    continue
                self.events.put(("transcribe_log", f"[{index}/{len(ids)}] {transcript.title[:30]}", "info"))
                try:
                    summary = summarizer.summarize(transcript)
                except Exception as exc:  # noqa: BLE001
                    self.events.put(("transcribe_log", f"   ⚠️ {exc}", "warn"))
                    failed += 1
                    continue
                if summary:
                    transcript.summary = summary
                    self.transcript_store.save(transcript)
                    ok += 1
                    self.events.put(("transcribe_log",
                                     f"   ✅ 要点：{summary.get('一句话总结', '')[:36]}", "ok"))
                else:
                    failed += 1
                self.events.put(("transcribe_item", {
                    "aweme_id": aweme_id, "title": transcript.title,
                    "chars": transcript.chars, "ok": True, "cached": False, "error": "",
                    "status": f"✅ {transcript.chars:,} 字 · 要点", "summary": bool(summary),
                }))
            self.events.put(("transcribe_done", {
                "ok": ok, "cached": 0, "failed": failed, "elapsed": 0, "error": "",
            }))

        threading.Thread(target=worker, daemon=True).start()

    def _summarizer(self):
        """按"问答"页选中的供应商/模型造一个要点服务；没配就 None。"""
        try:
            provider_id = str(self.settings.get("chat_provider_id") or "")
            model = str(self.settings.get("chat_model") or "")
            service = self.chat_service
            if not provider_id:
                providers = service.providers()
                if not providers:
                    return None
                provider_id = providers[0].id
                models = service.models(provider_id)
                if not models:
                    return None
                model = models[0].model_id
            if not model:
                models = service.models(provider_id)
                if not models:
                    return None
                model = models[0].model_id
            return service.summarizer(provider_id, model)
        except Exception as exc:  # noqa: BLE001
            log.warning("要点服务不可用：%s", exc)
            return None

    def export_transcripts(self, aweme_ids, out_root=None) -> None:
        from services.transcribe.export import export_transcripts, standalone_dir

        ids = [str(item) for item in (aweme_ids or []) if str(item).strip()]
        if not ids:
            messagebox.showinfo("没有数据", "先勾选几条已经转写过的作品。")
            return
        target = (
            Path(out_root) / "转写" if out_root
            else Path(getattr(self, "transcribe_output_dir", None) or standalone_dir())
        )
        try:
            root, count = export_transcripts(
                ids, store=self.transcript_store, out_root=target
            )
        except FileNotFoundError as exc:
            messagebox.showinfo("没有转写", str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("导出失败", f"{type(exc).__name__}: {exc}")
            return
        self.log_gui(f"✅ 转写已导出 {count} 条：{root}", "ok")
        try:
            import os

            os.startfile(str(root))  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ 问答

    def collect_transcripts(self, scope: str, video_ids=None):
        """给聊天页取上下文：单条 = 指定的那条；整个结果集 = 当前结果里的全部转写。"""
        ids = [str(item) for item in (video_ids or []) if str(item).strip()]
        if scope in ("pick", "picked"):
            # 只问勾选的这几条：不补、不退化成全部
            pass
        elif scope != "video":
            # 没有结果集时退回"全部已转写"：独立音频转写的也该能问
            ids = ids or self.result_page.all_ids() or self.transcript_store.ids()
        out = []
        seen = set()
        for aweme_id in ids:
            if aweme_id in seen:
                continue
            seen.add(aweme_id)
            transcript = self.transcript_store.load(aweme_id)
            if transcript is not None:
                out.append(transcript)
        return out

    def load_transcript(self, aweme_id: str):
        return self.transcript_store.load(aweme_id)

    def refresh_trans_meta(self) -> None:
        """把已经转写过的行状态回填到结果页（重开程序也看得到，不用再转一遍）。"""
        page = self.result_page
        for aweme_id in page.all_ids():
            transcript = self.transcript_store.load(aweme_id)
            if transcript is None:
                continue
            page.set_trans_meta(
                aweme_id, chars=transcript.chars,
                status=transcript.status_label(),
                summary=transcript.has_summary,
            )

    def current_video_ids_text(self) -> str:
        return "\n".join(self.result_page.all_ids())

    def open_chat(self, video_ids=None) -> None:
        ids = [str(item) for item in (video_ids or []) if str(item).strip()]
        self._select("chat")
        page = self.chat_page
        if ids:
            page.set_picked(ids)
        else:
            page._update_scope_label()

    def _on_close(self) -> None:
        if self.busy:
            if not messagebox.askyesno("正在运行", "任务还在跑，确定退出吗？"):
                return
            self.stop_event.set()
        self.destroy()


def main() -> int:
    app = DouyinApp()
    app.mainloop()
    return 0
