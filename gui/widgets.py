"""自绘控件。

tkinter 的原生控件在深色界面上都很丑（白底 Entry、3D 按钮、方角），所以关键控件
全部用 Canvas 自绘。每个控件都控制得比较克制：圆角、悬停态、禁用态，没有花活。

统一约定：**字体用点（pt），像素尺寸用 :func:`sc`**。这样 125%/150% 缩放下，
字号由 Tk 的 scaling 放大，间距由 sc 放大，两者比例一致，界面不会"字变大了但按钮没变"。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from gui import theme
from gui.theme import (
    AMBER,
    BG,
    BORDER,
    BORDER_LIGHT,
    CARD,
    CARD_ALT,
    CARD_HOVER,
    CYAN,
    CYAN_SOFT,
    FONT_BODY,
    FONT_BODY_BOLD,
    FONT_H1,
    FONT_H2,
    FONT_NUM,
    FONT_NUM_BIG,
    FONT_SMALL,
    FONT_TINY,
    GREEN,
    GREEN_SOFT,
    RED,
    RED_DARK,
    RED_DANGER_BORDER,
    RED_DANGER_HOVER,
    RED_SOFT,
    SIDEBAR,
    TEXT,
    TEXT_DIM,
    TEXT_MUTED,
    TEXT_ON_ACCENT,
    AMBER_SOFT,
    round_rect,
)

__all__ = [
    "sc",
    "RoundedCard",
    "FlatButton",
    "NavItem",
    "StatusPill",
    "LogView",
    "LabeledEntry",
    "Divider",
    "StatChip",
    "CheckBox",
    "Slider",
    "Segmented",
    "SectionTitle",
    "Banner",
    "refresh_theme_bindings",
]


def sc(value: float) -> int:
    """按 DPI 缩放像素尺寸。"""
    return int(round(value * theme._SCALE))


# --------------------------------------------------------------------- 卡片


class RoundedCard(tk.Frame):
    """圆角卡片。

    实现方式：底下一张 Canvas 画圆角矩形，上面盖一个带内边距的 Frame 装内容。
    因为内边距大于圆角半径，内容永远不会盖住圆角，所以不需要"Canvas 里塞窗口"
    那套麻烦的尺寸同步逻辑 —— 那种写法一不小心就会内容被裁掉。
    """

    def __init__(
        self,
        master,
        *,
        radius: int = 14,
        fill: str = CARD,
        outline: str = BORDER,
        padding: int = 18,
        **kwargs,
    ) -> None:
        parent_bg = kwargs.pop("bg", None) or self._parent_bg(master)
        super().__init__(master, bg=parent_bg, highlightthickness=0, bd=0, **kwargs)
        self._radius = sc(radius)
        self._fill = fill
        self._outline = outline
        self._pad = sc(padding)

        self._canvas = tk.Canvas(self, bg=parent_bg, highlightthickness=0, bd=0)
        self._canvas.place(x=0, y=0, relwidth=1, relheight=1)

        self.body = tk.Frame(self, bg=fill, highlightthickness=0, bd=0)
        self.body.pack(fill="both", expand=True, padx=self._pad, pady=self._pad)

        # 注意绑的是 canvas 自己的 <Configure>，不是外层 Frame 的。
        # 外层 Frame 尺寸变化时，子 Canvas 往往还没被 resize，读到的还是 1x1，
        # 于是圆角一次都画不出来（这个坑踩过一次，现象是"卡片永远是直角"）。
        self._canvas.bind("<Configure>", self._redraw)

    @staticmethod
    def _parent_bg(master) -> str:
        try:
            return master.cget("bg")
        except tk.TclError:
            return BG

    def _redraw(self, event=None) -> None:
        width = event.width if event is not None else self._canvas.winfo_width()
        height = event.height if event is not None else self._canvas.winfo_height()
        if width <= 2 or height <= 2:
            return
        self._canvas.delete("all")
        round_rect(
            self._canvas, 1, 1, width - 1, height - 1, self._radius,
            fill=self._fill, outline=self._outline, width=1,
        )

    def set_fill(self, fill: str) -> None:
        """换底色（比如"正在抓取"时整卡提亮）。"""
        self._fill = fill
        self.body.configure(bg=fill)
        self._redraw()


# --------------------------------------------------------------------- 按钮


class FlatButton(tk.Canvas):
    """圆角按钮。

    :param variant: ``primary``（红底白字）/ ``ghost``（描边）/ ``danger`` / ``subtle``
    """

    _VARIANTS = {
        "primary": {"fill": RED, "hover": RED_DARK, "fg": TEXT_ON_ACCENT, "outline": RED},
        "ghost": {"fill": CARD_ALT, "hover": CARD_HOVER, "fg": TEXT, "outline": BORDER_LIGHT},
        "subtle": {"fill": CARD, "hover": CARD_HOVER, "fg": TEXT_DIM, "outline": BORDER},
        "danger": {"fill": RED_SOFT, "hover": RED_DANGER_HOVER, "fg": RED,
                   "outline": RED_DANGER_BORDER},
    }

    def __init__(
        self,
        master,
        text: str,
        command: Optional[Callable[[], None]] = None,
        *,
        variant: str = "primary",
        width: int = 132,
        height: int = 40,
        radius: int = 10,
        font=None,
        bg: Optional[str] = None,
    ) -> None:
        parent_bg = bg or self._parent_bg(master)
        self._cw = sc(width)
        self._ch = sc(height)
        super().__init__(
            master, width=self._cw, height=self._ch, bg=parent_bg,
            highlightthickness=0, bd=0, cursor="hand2",
        )
        self.text = text
        self.command = command
        self.variant = variant if variant in self._VARIANTS else "primary"
        self.radius = sc(radius)
        self.font = font or FONT_BODY_BOLD
        self._enabled = True
        self._hover = False
        self._draw()
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)

    def set_text(self, text: str) -> None:
        """换按钮文案（"开始抓取" / "抓取评论" 这种模式相关文案）。"""
        self.text = text
        self._draw()

    @staticmethod
    def _parent_bg(master) -> str:
        try:
            return master.cget("bg")
        except tk.TclError:
            return CARD

    # -- 绘制

    def _draw(self) -> None:
        spec = dict(self._VARIANTS[self.variant])
        if not self._enabled:
            spec = {"fill": CARD_ALT, "hover": CARD_ALT, "fg": TEXT_MUTED, "outline": BORDER}
        elif self._hover:
            spec["fill"] = spec["hover"]

        self.delete("all")
        round_rect(
            self, 1, 1, self._cw - 1, self._ch - 1, self.radius,
            fill=spec["fill"], outline=spec["outline"], width=1,
        )
        self.create_text(
            self._cw / 2, self._ch / 2, text=self.text,
            fill=spec["fg"], font=self.font,
        )

    # -- 交互

    def _on_enter(self, _e=None) -> None:
        if not self._enabled:
            return
        self._hover = True
        self._draw()

    def _on_leave(self, _e=None) -> None:
        self._hover = False
        self._draw()

    def _on_press(self, _e=None) -> None:
        if not self._enabled:
            return
        self.configure(cursor="arrow")

    def _on_release(self, _e=None) -> None:
        if not self._enabled:
            return
        self.configure(cursor="hand2")
        # 松手时鼠标已经移出按钮就不触发，避免误点
        x, y = self.winfo_pointerxy()
        if not (self.winfo_rootx() <= x <= self.winfo_rootx() + self._cw
                and self.winfo_rooty() <= y <= self.winfo_rooty() + self._ch):
            return
        if self.command:
            self.command()

    # -- 状态

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self.configure(cursor="hand2" if enabled else "arrow")
        self._draw()


# --------------------------------------------------------------------- 导航


class NavItem(tk.Frame):
    """侧栏导航项：左边一条高亮条 + 图标 + 文字。"""

    def __init__(
        self,
        master,
        text: str,
        glyph: str,
        command: Callable[[], None],
        *,
        active: bool = False,
    ) -> None:
        super().__init__(master, bg=SIDEBAR, height=sc(46))
        self.pack_propagate(False)
        self.command = command
        self._active = active
        self._hover = False

        self._bar = tk.Frame(self, bg=SIDEBAR, width=sc(3))
        self._bar.pack(side="left", fill="y")

        self._label = tk.Label(
            self, text=f"  {glyph}   {text}", bg=SIDEBAR, fg=TEXT_DIM,
            font=FONT_BODY, anchor="w", padx=sc(12),
        )
        self._label.pack(side="left", fill="both", expand=True)

        for widget in (self, self._label, self._bar):
            widget.bind("<Button-1>", self._on_click)
            widget.bind("<Enter>", self._on_enter)
            widget.bind("<Leave>", self._on_leave)

        self._paint()

    def _paint(self) -> None:
        if self._active:
            bg, fg, bar = CARD, TEXT, RED
        elif self._hover:
            bg, fg, bar = CARD_ALT, TEXT, SIDEBAR
        else:
            bg, fg, bar = SIDEBAR, TEXT_DIM, SIDEBAR
        self.configure(bg=bg)
        self._label.configure(bg=bg, fg=fg)
        self._bar.configure(bg=bar)

    def _on_click(self, _e=None) -> None:
        self.command()

    def _on_enter(self, _e=None) -> None:
        self._hover = True
        self._paint()

    def _on_leave(self, _e=None) -> None:
        self._hover = False
        self._paint()

    def set_active(self, active: bool) -> None:
        self._active = active
        self._paint()


# --------------------------------------------------------------------- 状态胶囊


class StatusPill(tk.Canvas):
    """一个带圆点和文字的状态标签，用来显示"已登录 / 未登录 / 抓取中"。"""

    def __init__(self, master, text: str = "", *, tone: str = "muted",
                 bg: Optional[str] = None) -> None:
        parent_bg = bg or RoundedCard._parent_bg(master)
        super().__init__(master, height=sc(26), bg=parent_bg,
                         highlightthickness=0, bd=0)
        self._text = text
        self._tone = tone
        self._min_w = sc(96)
        self.configure(width=self._min_w)
        self._draw()

    _TONES = {
        "ok": (GREEN, GREEN_SOFT),
        "warn": (AMBER, AMBER_SOFT),
        "error": (RED, RED_SOFT),
        "info": (CYAN, CYAN_SOFT),
        "muted": (TEXT_MUTED, CARD_ALT),
    }

    def _draw(self) -> None:
        dot, fill = self._TONES.get(self._tone, self._TONES["muted"])
        height = sc(26)
        # 先量文字宽度再定胶囊宽度，省得文字被切
        self.delete("all")
        item = self.create_text(sc(30), height / 2, text=self._text, anchor="w",
                                fill=dot, font=FONT_SMALL)
        bbox = self.bbox(item)
        width = max(self._min_w, (bbox[2] if bbox else 0) + sc(16))
        self.configure(width=width)
        self.delete("all")
        round_rect(self, 1, 1, width - 1, height - 1, height / 2, fill=fill, outline=fill)
        self.create_oval(sc(11), height / 2 - sc(3), sc(17), height / 2 + sc(3),
                         fill=dot, outline=dot)
        self.create_text(sc(24), height / 2, text=self._text, anchor="w",
                         fill=dot, font=FONT_SMALL)

    def set(self, text: str, tone: str = "muted") -> None:
        self._text = text
        self._tone = tone
        self._draw()


# --------------------------------------------------------------------- 日志


class LogView(tk.Frame):
    """日志面板。按级别上色，自动滚到底。"""

    _COLORS = {
        "info": TEXT_DIM,
        "ok": GREEN,
        "warn": AMBER,
        "error": RED,
        "step": TEXT,
    }

    def __init__(self, master, *, bg: str = CARD, height: int = 8) -> None:
        super().__init__(master, bg=bg)
        self.text = tk.Text(
            self, bg=bg, fg=TEXT_DIM, font=FONT_SMALL, relief="flat",
            bd=0, highlightthickness=0, height=height, wrap="word",
            insertbackground=TEXT, padx=sc(4), pady=sc(2),
            selectbackground=BORDER_LIGHT, spacing1=sc(1), spacing3=sc(2),
        )
        self.text.pack(side="left", fill="both", expand=True)
        self.scroll = ttk.Scrollbar(
            self, orient="vertical", style="Dark.Vertical.TScrollbar",
            command=self.text.yview,
        )
        self.scroll.pack(side="right", fill="y", padx=(sc(4), 0))
        self.text.configure(yscrollcommand=self.scroll.set, state="disabled")

        for level, color in self._COLORS.items():
            self.text.tag_configure(level, foreground=color)
        self.text.tag_configure("dim", foreground=TEXT_MUTED)

    def append(self, message: str, level: str = "info") -> None:
        from datetime import datetime

        stamp = datetime.now().strftime("%H:%M:%S")
        self.text.configure(state="normal")
        self.text.insert("end", f"{stamp}  ", "dim")
        self.text.insert("end", message.rstrip() + "\n", level)
        self.text.see("end")
        self.text.configure(state="disabled")

    def clear(self) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")


# --------------------------------------------------------------------- 输入框


class LabeledEntry(tk.Frame):
    """带标题的输入框。焦点时描边变红，和整体强调色一致。"""

    def __init__(self, master, label: str, *, placeholder: str = "",
                 bg: str = CARD, width: int = 0) -> None:
        super().__init__(master, bg=bg)
        self._label = tk.Label(self, text=label, bg=bg, fg=TEXT_DIM, font=FONT_SMALL,
                               anchor="w")
        self._label.pack(fill="x", pady=(0, sc(6)))

        wrapper = tk.Frame(self, bg=CARD_ALT, highlightthickness=1,
                           highlightbackground=BORDER, highlightcolor=RED)
        wrapper.pack(fill="x")
        if width:
            wrapper.configure(width=sc(width))

        self.var = tk.StringVar()
        self.entry = tk.Entry(
            wrapper, textvariable=self.var, bg=CARD_ALT, fg=TEXT,
            insertbackground=TEXT, relief="flat", bd=0,
            font=FONT_BODY, highlightthickness=0,
        )
        self.entry.pack(fill="x", padx=sc(12), pady=sc(9))
        self._placeholder = placeholder
        self._showing_placeholder = False
        if placeholder:
            self._show_placeholder()
        self.entry.bind("<FocusIn>", self._on_focus_in)
        self.entry.bind("<FocusOut>", self._on_focus_out)
        # 切换任务模式时输入框可能一直持有焦点，不会再次触发 FocusIn。
        # 点击或第一次按键也主动清掉占位词，避免提示文字混进真实输入。
        self.entry.bind("<Button-1>", self._prepare_input, add="+")
        self.entry.bind("<KeyPress>", self._prepare_input, add="+")
        self._wrapper = wrapper

    def _show_placeholder(self) -> None:
        self._showing_placeholder = True
        self.entry.configure(fg=TEXT_MUTED)
        self.var.set(self._placeholder)

    def _on_focus_in(self, _e=None) -> None:
        self._wrapper.configure(highlightbackground=RED)
        self._prepare_input()

    def _prepare_input(self, _e=None) -> None:
        if self._showing_placeholder:
            self._showing_placeholder = False
            self.var.set("")
            self.entry.configure(fg=TEXT)

    def _on_focus_out(self, _e=None) -> None:
        self._wrapper.configure(highlightbackground=BORDER)
        if not self.var.get().strip() and self._placeholder:
            self._show_placeholder()

    def get(self) -> str:
        return "" if self._showing_placeholder else self.var.get().strip()

    def set(self, value: str) -> None:
        self._showing_placeholder = False
        self.entry.configure(fg=TEXT)
        self.var.set(value)

    def clear(self) -> None:
        """清空并重新显示占位提示（切换模式时用）。"""
        self.var.set("")
        self._showing_placeholder = False
        self.entry.configure(fg=TEXT)
        if self._placeholder and self.focus_get() is not self.entry:
            self._show_placeholder()

    def set_label(self, label: str) -> None:
        self._label.configure(text=label)

    def set_placeholder(self, placeholder: str) -> None:
        """换占位文案。当前正显示旧占位时同步换掉，否则保持用户输入不动。"""
        showing = self._showing_placeholder
        self._placeholder = placeholder
        focused = self.focus_get() is self.entry
        if showing and not focused:
            self._show_placeholder()
        elif showing:
            self._prepare_input()
        elif not self.var.get().strip() and placeholder and not focused:
            self._show_placeholder()


# --------------------------------------------------------------------- 杂项


class Divider(tk.Frame):
    def __init__(self, master, *, bg: str = CARD) -> None:
        super().__init__(master, bg=bg, height=1)
        tk.Frame(self, bg=BORDER, height=1).pack(fill="x", pady=sc(10))


class SectionTitle(tk.Frame):
    """小标题：一个短竖条 + 文字，视觉上分节但不抢戏。"""

    def __init__(self, master, text: str, *, bg: str = CARD,
                 subtitle: str = "") -> None:
        super().__init__(master, bg=bg)
        row = tk.Frame(self, bg=bg)
        row.pack(fill="x")
        tk.Frame(row, bg=RED, width=sc(3), height=sc(14)).pack(side="left", padx=(0, sc(8)))
        tk.Label(row, text=text, bg=bg, fg=TEXT, font=FONT_H2, anchor="w").pack(side="left")
        if subtitle:
            tk.Label(self, text=subtitle, bg=bg, fg=TEXT_MUTED, font=FONT_TINY,
                     anchor="w", justify="left").pack(fill="x", pady=(sc(4), 0))


class StatChip(tk.Frame):
    """一行紧凑指标：「已抓取 12」。比大数字方块省一半高度，塞在卡片标题行里刚好。"""

    def __init__(self, master, caption: str, value: str = "0", *,
                 bg: str = CARD, accent: str = TEXT) -> None:
        super().__init__(master, bg=bg)
        tk.Label(self, text=caption, bg=bg, fg=TEXT_MUTED,
                 font=FONT_TINY).pack(side="left")
        self._value = tk.Label(self, text=value, bg=bg, fg=accent,
                               font=FONT_BODY_BOLD)
        self._value.pack(side="left", padx=(sc(5), 0))

    def set(self, value) -> None:
        self._value.configure(text=str(value))


class CheckBox(tk.Frame):
    """自绘勾选框。

    不用 ``tk.Checkbutton`` 的原因：Windows 上它的指示器由系统主题绘制，深色背景里
    会出现一个刺眼的白方块，``selectcolor`` 在部分 Tk 版本还会被直接忽略。

    两种"点不动"要分开表达，否则界面会撒谎：

    * ``forced`` —— 必选项，永远是勾上的（作品信息表）；
    * ``locked`` —— 当前不可用（还没做的功能），显示成空框 + 灰字。
    """

    def __init__(self, master, text: str, variable=None, *, bg: str = CARD,
                 locked: bool = False, forced: bool = False, hint: str = "",
                 command: Optional[Callable[[], None]] = None) -> None:
        super().__init__(master, bg=bg)
        self.var = variable if variable is not None else tk.BooleanVar()
        self.locked = locked
        self.forced = forced
        self.command = command
        self._hover = False
        if forced:
            self.var.set(True)

        self._bg = bg
        self._top = tk.Frame(self, bg=bg)
        self._top.pack(anchor="w")
        top = self._top

        size = sc(18)
        cursor = "arrow" if (locked or forced) else "hand2"
        self._box = tk.Canvas(top, width=size, height=size, bg=bg,
                              highlightthickness=0, bd=0, cursor=cursor)
        self._box.pack(side="left")

        self._label = tk.Label(
            top, text=text, bg=bg, fg=TEXT_MUTED if (locked or forced) else TEXT,
            font=FONT_BODY, cursor=cursor,
        )
        self._label.pack(side="left", padx=(sc(8), 0))

        if hint:
            tk.Label(self, text=hint, bg=bg, fg=TEXT_MUTED, font=FONT_TINY,
                     anchor="w").pack(anchor="w", padx=(size + sc(8), 0))

        self._sync_interaction()

        self.var.trace_add("write", lambda *_: self._draw())
        self._draw()

    def _sync_interaction(self) -> None:
        """按 locked/forced 决定能不能点。切模式时要能重来一遍，所以拆成方法。"""
        interactive = not (self.locked or self.forced)
        cursor = "hand2" if interactive else "arrow"
        self._box.configure(cursor=cursor)
        self._label.configure(
            cursor=cursor, fg=TEXT if interactive else TEXT_MUTED
        )
        targets = (self, self._top, self._box, self._label)
        for widget in targets:
            if interactive:
                widget.bind("<Button-1>", self._toggle)
            else:
                widget.unbind("<Button-1>")
        for widget in (self._box, self._label):
            if interactive:
                widget.bind("<Enter>", self._on_enter)
                widget.bind("<Leave>", self._on_leave)
            else:
                widget.unbind("<Enter>")
                widget.unbind("<Leave>")

    def set_state(self, *, locked: Optional[bool] = None,
                  forced: Optional[bool] = None) -> None:
        """运行时改可用状态（切换"博主/视频"模式时用）。"""
        if locked is not None:
            self.locked = locked
        if forced is not None:
            self.forced = forced
            if forced:
                self.var.set(True)
        self._sync_interaction()
        self._draw()

    # -- 绘制

    def _draw(self) -> None:
        size = sc(18)
        self._box.delete("all")
        checked = bool(self.var.get())

        if checked and (self.forced or self.locked):
            fill, outline, tick = CARD_ALT, BORDER_LIGHT, TEXT_DIM
        elif checked:
            fill, outline, tick = RED, RED, TEXT_ON_ACCENT
        else:
            fill = CARD_ALT
            outline = BORDER_LIGHT if self._hover else BORDER
            tick = None

        round_rect(self._box, 1, 1, size - 1, size - 1, sc(5),
                   fill=fill, outline=outline, width=1)
        if checked:
            scale = size / 18.0
            self._box.create_line(
                4.6 * scale, 9.3 * scale,
                7.5 * scale, 12.3 * scale,
                13.5 * scale, 5.9 * scale,
                fill=tick, width=max(1, int(round(2 * scale))),
                capstyle="round", joinstyle="round",
            )

    # -- 交互

    def _on_enter(self, _e=None) -> None:
        self._hover = True
        self._draw()

    def _on_leave(self, _e=None) -> None:
        self._hover = False
        self._draw()

    def _toggle(self, _e=None) -> None:
        if self.locked or self.forced:
            return
        self.var.set(not self.var.get())
        if self.command:
            self.command()


class Slider(tk.Canvas):
    """自绘滑杆。

    不用 ``ttk.Scale``：clam 主题下它的滑道会画成一圈浅色描边，滑块是个小方块，
    在深色底上像没渲染完。这里画成"深灰轨道 + 品牌色已选段 + 圆形滑块"，
    和整体风格一致。
    """

    def __init__(self, master, from_: float, to: float, value: float, *,
                 bg: str = CARD, height: int = 26,
                 command: Optional[Callable[[float], None]] = None) -> None:
        super().__init__(master, bg=bg, height=sc(height),
                         highlightthickness=0, bd=0, cursor="hand2")
        self._from = float(from_)
        self._to = float(to)
        self._value = float(value)
        self.command = command
        self._drag = False
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)

    # -- 坐标换算

    def _pad(self) -> int:
        return sc(9)

    def _span(self) -> float:
        width = self.winfo_width() - 2 * self._pad()
        return max(1.0, float(width))

    def _value_to_x(self, value: float) -> float:
        ratio = (value - self._from) / max(1e-6, self._to - self._from)
        return self._pad() + ratio * self._span()

    def _x_to_value(self, x: float) -> float:
        ratio = (x - self._pad()) / self._span()
        ratio = max(0.0, min(1.0, ratio))
        return self._from + ratio * (self._to - self._from)

    # -- 绘制

    def _draw(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        height = self.winfo_height()
        if width <= 2 or height <= 2:
            return

        center = height / 2
        thickness = sc(4)
        radius = thickness / 2
        track = (self._pad(), center - radius, width - self._pad(), center + radius)

        round_rect(self, *track, radius=radius, fill=CARD_ALT, outline=CARD_ALT)

        x = self._value_to_x(self._value)
        if x > self._pad() + 1:
            round_rect(self, self._pad(), center - radius, x, center + radius,
                       radius=radius, fill=RED, outline=RED)

        r = sc(7)
        self.create_oval(x - r, center - r, x + r, center + r,
                         fill=RED, outline=RED)
        self.create_oval(x - r + sc(2), center - r + sc(2),
                         x + r - sc(2), center + r - sc(2),
                         fill=CARD, outline=CARD)

    # -- 交互

    def _on_press(self, event) -> None:
        self._drag = True
        self._apply(self._x_to_value(event.x))

    def _on_drag(self, event) -> None:
        if self._drag:
            self._apply(self._x_to_value(event.x))

    def _on_release(self, _event=None) -> None:
        self._drag = False

    def _apply(self, value: float) -> None:
        self._value = round(max(self._from, min(self._to, value)), 1)
        self._draw()
        if self.command:
            self.command(self._value)

    # -- 取值

    def get(self) -> float:
        return round(self._value, 1)

    def set(self, value: float) -> None:
        self._value = max(self._from, min(self._to, float(value)))
        self._draw()


class Segmented(tk.Frame):
    """分段切换（"博主 / 视频 / 文件" 那种）。

    选中态用"文字变亮 + 下方红色细线"表示，和左侧导航条是同一套语言，
    比给每个选项画一个圆角胶囊更省事，也不会在深色底上糊成一片。
    """

    def __init__(self, master, options, *, bg: str = CARD,
                 on_change: Optional[Callable[[str], None]] = None) -> None:
        super().__init__(master, bg=bg)
        self._bg = bg
        self._on_change = on_change
        self._items = {}
        self._current = ""

        for key, label in options:
            holder = tk.Frame(self, bg=bg)
            holder.pack(side="left", padx=(0, sc(20)))
            text = tk.Label(holder, text=label, bg=bg, fg=TEXT_MUTED,
                            font=FONT_SMALL, cursor="hand2")
            text.pack(pady=(sc(2), sc(3)))
            bar = tk.Frame(holder, bg=bg, height=sc(2))
            bar.pack(fill="x", padx=sc(1), pady=(0, sc(1)))
            for widget in (holder, text, bar):
                widget.bind("<Button-1>", lambda _e, k=key: self.set(k, fire=True))
            self._items[key] = (text, bar)

        if options:
            self.set(options[0][0])

    def set(self, key: str, *, fire: bool = False) -> None:
        if key not in self._items:
            return
        changed = key != self._current
        self._current = key
        for item_key, (text, bar) in self._items.items():
            active = item_key == key
            text.configure(fg=TEXT if active else TEXT_MUTED)
            bar.configure(bg=RED if active else self._bg)
        if fire and changed and self._on_change:
            self._on_change(key)

    def set_label(self, key: str, label: str) -> None:
        """改某个选项的文案（页签上带数量时用）。"""
        if key in self._items:
            self._items[key][0].configure(text=label)

    def get(self) -> str:
        return self._current


class Banner(tk.Frame):
    """横幅提示。用于"登录态已过期"这类需要显眼但不需要弹窗的消息。"""

    _STYLES = {
        "info": (CYAN, CYAN_SOFT),
        "warn": (AMBER, AMBER_SOFT),
        "error": (RED, RED_SOFT),
        "ok": (GREEN, GREEN_SOFT),
    }

    def __init__(self, master, text: str = "", *, tone: str = "info",
                 bg: Optional[str] = None) -> None:
        parent_bg = bg or RoundedCard._parent_bg(master)
        super().__init__(master, bg=parent_bg)
        fg, fill = self._STYLES.get(tone, self._STYLES["info"])
        self._inner = tk.Frame(self, bg=fill)
        self._inner.pack(fill="x")
        self._label = tk.Label(
            self._inner, text=text, bg=fill, fg=fg, font=FONT_SMALL,
            anchor="w", justify="left", wraplength=sc(560), padx=sc(12), pady=sc(9),
        )
        self._label.pack(fill="x")

    def set(self, text: str, tone: str = "info") -> None:
        fg, fill = self._STYLES.get(tone, self._STYLES["info"])
        self._inner.configure(bg=fill)
        self._label.configure(text=text, bg=fill, fg=fg)

    def hide(self) -> None:
        self._inner.pack_forget()

    def show(self) -> None:
        self._inner.pack(fill="x")


def refresh_theme_bindings() -> None:
    """主题切换后刷新本模块缓存的颜色与控件状态表。"""
    for name in theme.DARK:
        globals()[name] = getattr(theme, name)

    FlatButton._VARIANTS = {
        "primary": {"fill": RED, "hover": RED_DARK, "fg": TEXT_ON_ACCENT, "outline": RED},
        "ghost": {"fill": CARD_ALT, "hover": CARD_HOVER, "fg": TEXT, "outline": BORDER_LIGHT},
        "subtle": {"fill": CARD, "hover": CARD_HOVER, "fg": TEXT_DIM, "outline": BORDER},
        "danger": {"fill": RED_SOFT, "hover": RED_DANGER_HOVER, "fg": RED,
                   "outline": RED_DANGER_BORDER},
    }
    StatusPill._TONES = {
        "ok": (GREEN, GREEN_SOFT),
        "warn": (AMBER, AMBER_SOFT),
        "error": (RED, RED_SOFT),
        "info": (CYAN, CYAN_SOFT),
        "muted": (TEXT_MUTED, CARD_ALT),
    }
    LogView._COLORS = {
        "info": TEXT_DIM,
        "ok": GREEN,
        "warn": AMBER,
        "error": RED,
        "step": TEXT,
    }
    Banner._STYLES = {
        "info": (CYAN, CYAN_SOFT),
        "warn": (AMBER, AMBER_SOFT),
        "error": (RED, RED_SOFT),
        "ok": (GREEN, GREEN_SOFT),
    }
