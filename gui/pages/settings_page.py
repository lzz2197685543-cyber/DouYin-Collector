"""设置页：抓取节奏、登录管理、数据目录。

这里的每一项都直接对应一个真实存在的坑，不是摆设：

* **请求间隔**：抖音对固定节奏极其敏感。间隔 0.3 秒连打十几页必进验证码，
  1.2 秒以上基本安全；
* **每页条数**：超过 20 服务端会开始返回空列表（看着像"抓完了"），所以给的上限是 30；
* **页数上限**：有的博主一万多条，翻到底要十几分钟，给个安全阀。
"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from gui import theme
from gui.theme import (
    AMBER,
    BG,
    CARD,
    CARD_ALT,
    FONT_NUM,
    FONT_SMALL,
    FONT_TINY,
    GREEN,
    RED,
    TEXT,
    TEXT_DIM,
    TEXT_MUTED,
)
from gui.widgets import CheckBox, Divider, FlatButton, RoundedCard, SectionTitle, Slider, sc
from utils import config_store
from utils.paths import EXPORT_DIR, LOG_DIR, SESSION_DIR

PAGE_SIZE_CHOICES = ["18", "24", "30"]

#: 搜索结果条数可选值
from utils.config_store import SEARCH_LIMIT_CHOICES  # noqa: E402  选项表放一处


class SettingsPage(tk.Frame):
    def __init__(self, master, app) -> None:
        super().__init__(master, bg=BG)
        self.app = app
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        # 设置项越来越多，窗口矮的时候要能滚：整页塞进 Canvas，而不是裁掉底部
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0, bd=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(
            self, orient="vertical", command=self.canvas.yview,
            style="Dark.Vertical.TScrollbar",
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=scrollbar.set)

        inner = tk.Frame(self.canvas, bg=BG)
        window = self.canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind(
            "<Configure>",
            lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
        )
        self.canvas.bind(
            "<Configure>",
            lambda event: self.canvas.itemconfigure(window, width=event.width),
        )
        self.canvas.bind(
            "<MouseWheel>",
            lambda event: self.canvas.yview_scroll(int(-event.delta / 120), "units"),
        )

        card = RoundedCard(inner, padding=20)
        card.pack(fill="x", padx=sc(20), pady=(0, sc(16)))
        body = card.body

        SectionTitle(
            body, "抓取节奏",
            subtitle="请求太快会触发抖音风控（验证码 / 空列表）。默认值适合大多数情况。",
        ).pack(fill="x", pady=(0, sc(16)))

        # --- 请求间隔 ---
        interval_row = tk.Frame(body, bg=CARD)
        interval_row.pack(fill="x", pady=(0, sc(6)))
        tk.Label(interval_row, text="请求间隔", bg=CARD, fg=TEXT, font=FONT_SMALL,
                 width=10, anchor="w").pack(side="left")

        self.interval_var = tk.DoubleVar(value=float(app.settings["min_interval"]))
        self.interval_slider = Slider(
            interval_row, 0.4, 4.0, float(app.settings["min_interval"]),
            bg=CARD, command=self._on_interval_change,
        )
        self.interval_slider.pack(side="left", fill="x", expand=True,
                                  padx=(sc(10), sc(10)))

        self.interval_label = tk.Label(
            interval_row, text=f"{app.settings['min_interval']:.1f} 秒", bg=CARD,
            fg=TEXT_DIM, font=FONT_NUM, width=8, anchor="e",
        )
        self.interval_label.pack(side="left")

        self.interval_tip = tk.Label(
            body, text="", bg=CARD, fg=TEXT_MUTED, font=FONT_TINY, anchor="w",
        )
        self.interval_tip.pack(fill="x", padx=(sc(96), 0), pady=(0, sc(14)))
        self._update_interval_tip()

        # --- 每页条数 / 页数上限 ---
        num_row = tk.Frame(body, bg=CARD)
        num_row.pack(fill="x", pady=(0, sc(14)))

        tk.Label(num_row, text="每页条数", bg=CARD, fg=TEXT, font=FONT_SMALL,
                 width=10, anchor="w").pack(side="left")
        self.page_size_box = ttk.Combobox(
            num_row, values=PAGE_SIZE_CHOICES, state="readonly",
            style="Dark.TCombobox", width=6, font=FONT_SMALL,
        )
        self.page_size_box.set(str(app.settings["page_size"]))
        self.page_size_box.pack(side="left", padx=(sc(10), sc(24)))

        tk.Label(num_row, text="页数上限", bg=CARD, fg=TEXT, font=FONT_SMALL,
                 width=8, anchor="w").pack(side="left")
        self.max_pages_var = tk.StringVar(value=str(app.settings["max_pages"]))
        entry_box = tk.Frame(num_row, bg=CARD_ALT, highlightthickness=1,
                             highlightbackground=theme.BORDER)
        entry_box.pack(side="left", padx=(sc(10), 0))
        tk.Entry(
            entry_box, textvariable=self.max_pages_var, bg=CARD_ALT, fg=TEXT,
            relief="flat", bd=0, width=8, font=FONT_NUM,
            insertbackground=TEXT, highlightthickness=0,
        ).pack(padx=sc(8), pady=sc(5))

        # --- 评论默认值 ---
        comment_row = tk.Frame(body, bg=CARD)
        comment_row.pack(fill="x", pady=(0, sc(6)))

        # --- 搜索结果条数 ---
        search_row = tk.Frame(body, bg=CARD)
        search_row.pack(fill="x", pady=(0, sc(6)))

        tk.Label(search_row, text="搜索条数", bg=CARD, fg=TEXT, font=FONT_SMALL,
                 width=10, anchor="w").pack(side="left")
        self.search_limit_box = ttk.Combobox(
            search_row, values=SEARCH_LIMIT_CHOICES, state="readonly",
            style="Dark.TCombobox", width=6, font=FONT_SMALL,
        )
        self.search_limit_box.set(str(app.settings.get("search_limit", 100)))
        self.search_limit_box.pack(side="left", padx=(sc(10), sc(12)))
        tk.Label(search_row, text="一次搜索最多导出多少条（想抓全就调大，翻页很便宜）",
                 bg=CARD, fg=TEXT_MUTED, font=FONT_TINY).pack(side="left")

        tk.Label(comment_row, text="评论上限", bg=CARD, fg=TEXT, font=FONT_SMALL,
                 width=10, anchor="w").pack(side="left")
        self.comment_limit_box = ttk.Combobox(
            comment_row, values=["20", "50", "100", "200", "500"], state="readonly",
            style="Dark.TCombobox", width=6, font=FONT_SMALL,
        )
        self.comment_limit_box.set(str(app.settings["comment_limit"]))
        self.comment_limit_box.pack(side="left", padx=(sc(10), sc(12)))

        tk.Label(comment_row, text="每条视频最多抓多少条评论", bg=CARD, fg=TEXT_MUTED,
                 font=FONT_TINY).pack(side="left")

        Divider(body, bg=CARD).pack(fill="x")

        # --- 运行方式 ---
        SectionTitle(body, "运行方式").pack(fill="x", pady=(sc(4), sc(12)))

        self.headless_var = tk.BooleanVar(value=bool(app.settings["headless"]))
        CheckBox(
            body, "后台静默运行（不显示浏览器窗口）", self.headless_var,
            bg=CARD, command=self._save,
        ).pack(anchor="w")

        tk.Label(
            body, text="关掉之后能看到浏览器在做什么，适合排查「怎么抓不到数据」。",
            bg=CARD, fg=TEXT_MUTED, font=FONT_TINY, anchor="w",
        ).pack(fill="x", padx=(sc(22), 0), pady=(sc(2), 0))

        Divider(body, bg=CARD).pack(fill="x")

        # --- 登录 ---
        SectionTitle(body, "登录态").pack(fill="x", pady=(sc(4), sc(12)))

        self.login_line = tk.Frame(body, bg=CARD)
        self.login_line.pack(fill="x", pady=(0, sc(10)))

        self.login_text = tk.Label(
            self.login_line, text="", bg=CARD, fg=TEXT_DIM, font=FONT_SMALL,
            anchor="w", justify="left", wraplength=sc(560),
        )
        self.login_text.pack(side="left", fill="x", expand=True)

        buttons = tk.Frame(self.login_line, bg=CARD)
        buttons.pack(side="right")

        self.relogin_button = FlatButton(
            buttons, "重新扫码", lambda: self.app.start_login(), variant="ghost",
            width=100, height=34, bg=CARD,
        )
        self.relogin_button.pack(side="left")

        self.logout_button = FlatButton(
            buttons, "清除登录态", self._logout, variant="danger",
            width=110, height=34, bg=CARD,
        )
        self.logout_button.pack(side="left", padx=(sc(8), 0))

        Divider(body, bg=CARD).pack(fill="x")

        # --- 问答提示词 ---
        SectionTitle(body, "问答提示词").pack(fill="x", pady=(sc(4), sc(8)))

        prompt_row = tk.Frame(body, bg=CARD)
        prompt_row.pack(fill="x", pady=(0, sc(4)))
        self.prompt_text = tk.Label(
            prompt_row, text="", bg=CARD, fg=TEXT_DIM, font=FONT_SMALL,
            anchor="w", justify="left",
        )
        self.prompt_text.pack(side="left", fill="x", expand=True)
        FlatButton(
            prompt_row, "编辑提示词…", self._edit_prompts, variant="ghost",
            width=120, height=30, bg=CARD, font=FONT_SMALL,
        ).pack(side="right")

        tk.Label(
            body,
            text="材料问答/自由聊天只写规则；要点生成支持 {title} {author} {duration} {text} 占位符；留空 = 内置默认。",
            bg=CARD, fg=TEXT_MUTED, font=FONT_TINY, anchor="w",
        ).pack(fill="x", pady=(0, sc(4)))

        Divider(body, bg=CARD).pack(fill="x")

        # --- 目录 ---
        SectionTitle(body, "数据位置").pack(fill="x", pady=(sc(4), sc(12)))

        for label, path in (("导出文件", EXPORT_DIR), ("登录快照", SESSION_DIR), ("日志", LOG_DIR)):
            row = tk.Frame(body, bg=CARD)
            row.pack(fill="x", pady=(0, sc(6)))
            tk.Label(row, text=label, bg=CARD, fg=TEXT_DIM, font=FONT_SMALL,
                     width=10, anchor="w").pack(side="left")
            tk.Label(row, text=str(path), bg=CARD, fg=TEXT_MUTED, font=FONT_TINY,
                     anchor="w").pack(side="left", fill="x", expand=True)
            FlatButton(
                row, "打开", lambda p=path: self._open(p), variant="subtle",
                width=52, height=24, bg=CARD, font=FONT_TINY,
            ).pack(side="right")

        self.refresh_login()
        self.refresh_prompts()

    def refresh_prompts(self) -> None:
        from services.chat import prompts

        custom = prompts.custom()
        parts = []
        for label, key, default in (
            ("材料问答", "material", prompts.DEFAULT_MATERIAL),
            ("自由聊天", "free", prompts.DEFAULT_FREE),
            ("要点生成", "summary", prompts.DEFAULT_SUMMARY_USER),
        ):
            value = custom[key].strip()
            if value:
                parts.append(f"{label}：自定义 {len(value)} 字")
            else:
                parts.append(f"{label}：内置默认")
        self.prompt_text.configure(text="    ".join(parts))

    def _edit_prompts(self) -> None:
        from gui.pages.chat_extras import edit_prompts

        edit_prompts(self, self)
        self.refresh_prompts()

    # ------------------------------------------------------------------ 事件

    def _on_interval_change(self, value: float = None) -> None:
        value = round(float(value if value is not None else self.interval_slider.get()), 1)
        self.interval_label.configure(text=f"{value:.1f} 秒")
        self._update_interval_tip(value)
        self._save()

    def _update_interval_tip(self, value: float = None) -> None:
        value = float(value if value is not None else self.interval_slider.get())
        if value < 0.8:
            text, color = "偏快，长列表容易触发验证码", AMBER
        elif value < 2.0:
            text, color = "稳妥", GREEN
        else:
            text, color = "很慢但最安全", TEXT_MUTED
        self.interval_tip.configure(text=text, fg=color)

    def _save(self, _event=None) -> None:
        try:
            page_size = int(self.page_size_box.get())
        except (TypeError, ValueError):
            page_size = 18
        try:
            comment_limit = int(self.comment_limit_box.get())
        except (TypeError, ValueError):
            comment_limit = 50
        try:
            search_limit = max(10, int(self.search_limit_box.get()))
        except (TypeError, ValueError):
            search_limit = 100
        try:
            max_pages = max(1, int(self.max_pages_var.get()))
        except (TypeError, ValueError):
            max_pages = 300

        self.app.settings.update(
            {
                "min_interval": round(float(self.interval_slider.get()), 1),
                "page_size": page_size,
                "max_pages": max_pages,
                "comment_limit": comment_limit,
                "search_limit": search_limit,
                "headless": bool(self.headless_var.get()),
            }
        )
        config_store.save(self.app.settings)

    def refresh_login(self) -> None:
        state = self.app.login_state
        if state["valid"]:
            days = state.get("days_left")
            nickname = state.get("nickname") or ""
            head = f"已登录：{nickname}" if nickname else "已登录"
            if isinstance(days, (int, float)):
                head += f"   剩余 {days:.0f} 天"
            self.login_text.configure(
                text=head + f"\n快照文件：{Path(state['snapshot_path']).name}"
                            f"（{state['cookie_count']} 条 Cookie）",
                fg=GREEN,
            )
        else:
            self.login_text.configure(
                text=f"未登录：{state['reason']}", fg=AMBER if state["cookie_count"] else TEXT_MUTED
            )

    def _logout(self) -> None:
        if not messagebox.askyesno(
            "清除登录态",
            "会删掉本地保存的 Cookie 快照和浏览器 Profile，下次需要重新扫码。\n确定吗？",
        ):
            return
        from core.login import logout

        try:
            logout(drop_profile=True)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("清除失败", str(exc))
            return
        self.app.refresh_login_badge()
        self.refresh_login()

    def _open(self, path: Path) -> None:
        import os
        import subprocess
        import sys

        try:
            path.mkdir(parents=True, exist_ok=True)
            if sys.platform.startswith("win"):
                os.startfile(str(path))  # noqa: S606
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("打不开", str(exc))
