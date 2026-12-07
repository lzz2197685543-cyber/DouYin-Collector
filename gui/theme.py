"""界面主题：配色、字体、ttk 样式、圆角绘制。

审美上的取舍说明一下，免得后面被"优化"掉：

* **深色底 + 卡片分层的做法**取自现在主流桌面工具（抖音自己的创作服务平台也是深色）。
  纯黑会显得脏，所以底是 ``#0D0F14``（带一点蓝），卡片 ``#171B24``，靠明度差分层，
  不用大面积描边。
* **品牌色只用在关键动作上**：抖音红 ``#FE2C55`` 只给"开始抓取"这类主按钮和进度条，
  青色 ``#25F4EE`` 只给状态点缀。满屏品牌色会廉价。
* **不用 tkinter 默认控件外观**。ttk 的 Treeview / Combobox / Scale 全部重写样式，
  否则深色底上会出现刺眼的白色滚动条和灰色 3D 边框 —— 这是 tkinter GUI 显土的头号原因。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

# --------------------------------------------------------------------- 配色

DARK = {
    "BG": "#0D0F14",
    "SIDEBAR": "#11141B",
    "CARD": "#171B24",
    "CARD_ALT": "#1B2029",
    "CARD_HOVER": "#202633",
    "BORDER": "#242B38",
    "BORDER_LIGHT": "#2E3646",
    "TEXT": "#E9EBEF",
    "TEXT_DIM": "#98A2B3",
    "TEXT_MUTED": "#5E6878",
    "TEXT_ON_ACCENT": "#FFFFFF",
    "RED": "#FE2C55",
    "RED_DARK": "#D91E44",
    "RED_SOFT": "#2A141B",
    "RED_DANGER_HOVER": "#3A1B23",
    "RED_DANGER_BORDER": "#4A1D28",
    "CYAN": "#25F4EE",
    "CYAN_SOFT": "#0E2A2C",
    "GREEN": "#22C55E",
    "GREEN_SOFT": "#10251A",
    "AMBER": "#F5A524",
    "AMBER_SOFT": "#2A2110",
    "SELECT_BG": "#2A1F26",
}

LIGHT = {
    "BG": "#F4F5F7",
    "SIDEBAR": "#FAFBFC",
    "CARD": "#FFFFFF",
    "CARD_ALT": "#F0F2F5",
    "CARD_HOVER": "#E7EAF0",
    "BORDER": "#DDE1E8",
    "BORDER_LIGHT": "#C9CFD9",
    "TEXT": "#171A21",
    "TEXT_DIM": "#596273",
    "TEXT_MUTED": "#7C8697",
    "TEXT_ON_ACCENT": "#FFFFFF",
    "RED": "#E9254D",
    "RED_DARK": "#C7193D",
    "RED_SOFT": "#FDECEF",
    "RED_DANGER_HOVER": "#F9DDE3",
    "RED_DANGER_BORDER": "#F2BCC8",
    "CYAN": "#078F91",
    "CYAN_SOFT": "#E2F5F4",
    "GREEN": "#15803D",
    "GREEN_SOFT": "#E8F6EC",
    "AMBER": "#B56A00",
    "AMBER_SOFT": "#FFF3D9",
    "SELECT_BG": "#F8DDE4",
}

_THEME_MODE = "dark"


def set_mode(mode: str) -> str:
    """选择配色并更新模块级颜色常量。

    页面和自绘控件会在导入时缓存颜色，因此应用入口必须先调用这里，再导入页面模块。
    """
    global _THEME_MODE
    _THEME_MODE = "light" if str(mode).lower() == "light" else "dark"
    globals().update(LIGHT if _THEME_MODE == "light" else DARK)
    return _THEME_MODE


set_mode("dark")

# --------------------------------------------------------------------- 字体

FONT_FAMILY = "Microsoft YaHei UI"

FONT_TITLE = (FONT_FAMILY, 22, "bold")
FONT_H1 = (FONT_FAMILY, 15, "bold")
FONT_H2 = (FONT_FAMILY, 12, "bold")
FONT_BODY = (FONT_FAMILY, 10)
FONT_BODY_BOLD = (FONT_FAMILY, 10, "bold")
FONT_SMALL = (FONT_FAMILY, 9)
FONT_TINY = (FONT_FAMILY, 8)
FONT_NUM = (FONT_FAMILY, 10)
FONT_NUM_BIG = (FONT_FAMILY, 16, "bold")

#: 像素缩放系数，由 :func:`setup_dpi` 写入。字用点（Tk 自己缩放），
#: 间距和控件尺寸用 ``sc()`` 乘这个系数，两者才不会脱节。
_SCALE = 1.0


def set_scale(scale: float) -> None:
    global _SCALE
    _SCALE = max(0.8, min(3.0, float(scale or 1.0)))


def setup_dpi(root: tk.Tk) -> float:
    """让高分屏上的字不糊、不缩成蚂蚁。

    Windows 默认会把 Tk 当成 DPI 不敏感程序然后整体拉伸位图，字就发虚。这里声明
    per-monitor 感知，再按实际 DPI 重设 ``tk scaling``（Tk 的 scaling 单位是
    像素/点，默认 96dpi 对应 1.333）。
    """
    scale = 1.0
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:  # noqa: BLE001 —— Win7 没有 shcore
            ctypes.windll.user32.SetProcessDPIAware()
        try:
            dpi = ctypes.windll.user32.GetDpiForSystem()
        except Exception:  # noqa: BLE001
            dpi = 96
        if dpi:
            scale = dpi / 96.0
            root.tk.call("tk", "scaling", dpi / 72.0)
    except Exception:  # noqa: BLE001 —— 非 Windows 或权限不足就按 1.0
        pass
    return scale


# --------------------------------------------------------------------- 圆角


def round_rect(canvas: tk.Canvas, x1: int, y1: int, x2: int, y2: int, radius: int, **kwargs):
    """在 Canvas 上画圆角矩形。

    Tk 没有圆角图元，用 ``smooth=True`` 的多边形近似：四个角各放两个控制点，
    曲线经过它们就把直角磨圆了。半径要限制在边长一半以内，否则会画出麻花。
    """
    radius = max(0, min(radius, (x2 - x1) // 2, (y2 - y1) // 2))
    points = [
        x1 + radius, y1,
        x2 - radius, y1,
        x2, y1,
        x2, y1 + radius,
        x2, y2 - radius,
        x2, y2,
        x2 - radius, y2,
        x1 + radius, y2,
        x1, y2,
        x1, y2 - radius,
        x1, y1 + radius,
        x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, splinesteps=24, **kwargs)


# --------------------------------------------------------------------- ttk 样式


def apply_theme(root: tk.Tk) -> ttk.Style:
    """统一 ttk 控件外观。所有"看起来是默认灰色"的地方都在这里救回来。"""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")  # clam 最容易被完全改色，默认的 vista 改不动
    except tk.TclError:
        pass

    root.configure(bg=BG)

    # ---- 表格 ----
    style.configure(
        "Dark.Treeview",
        background=CARD,
        fieldbackground=CARD,
        foreground=TEXT,
        borderwidth=0,
        rowheight=30,
        font=FONT_SMALL,
    )
    style.configure(
        "Dark.Treeview.Heading",
        background=CARD_ALT,
        foreground=TEXT_DIM,
        relief="flat",
        borderwidth=0,
        font=FONT_SMALL,
        padding=(8, 8),
    )
    style.map(
        "Dark.Treeview.Heading",
        background=[("active", CARD_HOVER)],
    )
    style.map(
        "Dark.Treeview",
        background=[("selected", SELECT_BG)],
        foreground=[("selected", TEXT)],
    )
    style.layout("Dark.Treeview", [
        ("Dark.Treeview.treearea", {"sticky": "nswe"}),
    ])

    # ---- 滚动条：细、无箭头、深色 ----
    for orient, name in (("vertical", "Vertical"), ("horizontal", "Horizontal")):
        style.layout(f"Dark.{name}.TScrollbar", [
            (f"{name}.Scrollbar.trough", {
                "sticky": "ns" if orient == "vertical" else "ew",
                "children": [
                    (f"{name}.Scrollbar.thumb", {
                        "expand": "1",
                        "sticky": "nswe" if orient == "vertical" else "ew",
                    })
                ],
            })
        ])
        style.configure(
            f"Dark.{name}.TScrollbar",
            troughcolor=CARD,
            background=BORDER_LIGHT,
            bordercolor=CARD,
            arrowcolor=TEXT_MUTED,
            relief="flat",
            borderwidth=0,
            width=8,
        )
        style.map(f"Dark.{name}.TScrollbar", background=[("active", TEXT_MUTED)])

    # ---- 下拉框 ----
    style.configure(
        "Dark.TCombobox",
        fieldbackground=CARD_ALT,
        background=CARD_ALT,
        foreground=TEXT,
        arrowcolor=TEXT_DIM,
        bordercolor=BORDER,
        lightcolor=BORDER,
        darkcolor=BORDER,
        borderwidth=0,
        relief="flat",
        padding=(10, 7),
    )
    style.map(
        "Dark.TCombobox",
        fieldbackground=[("readonly", CARD_ALT)],
        foreground=[("readonly", TEXT)],
        bordercolor=[("focus", RED)],
        lightcolor=[("focus", RED)],
        darkcolor=[("focus", RED)],
    )
    # 下拉列表本身是 Tk 的 Listbox，只能通过 option 数据库改
    root.option_add("*TCombobox*Listbox.background", CARD_ALT)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", RED)
    root.option_add("*TCombobox*Listbox.selectForeground", TEXT_ON_ACCENT)
    root.option_add("*TCombobox*Listbox.borderWidth", 0)

    # ---- 进度条 ----
    style.configure(
        "Dark.Horizontal.TProgressbar",
        troughcolor=CARD_ALT,
        background=RED,
        bordercolor=CARD_ALT,
        lightcolor=RED,
        darkcolor=RED,
        borderwidth=0,
        thickness=8,
    )

    # ---- 滑杆 ----
    style.configure(
        "Dark.Horizontal.TScale",
        background=CARD,
        troughcolor=CARD_ALT,
        bordercolor=CARD,
        lightcolor=RED,
        darkcolor=RED,
    )

    # ---- 勾选框 ----
    style.configure(
        "Dark.TCheckbutton",
        background=CARD,
        foreground=TEXT,
        focuscolor=CARD,
        font=FONT_BODY,
    )
    style.map(
        "Dark.TCheckbutton",
        background=[("active", CARD)],
        foreground=[("disabled", TEXT_MUTED)],
        indicatorcolor=[("selected", RED), ("!selected", CARD_ALT)],
    )

    return style
