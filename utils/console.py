"""控制台编码修正。

Windows 上 Python 默认按控制台代码页（中文系统是 cp936）往 stdout 写。一旦输出
里有中文，重定向到管道/被别的程序捕获时就变成乱码 —— 这个项目在 GUI 里也要把
同样的文本显示出来，所以统一按 UTF-8 输出。

在**任何入口脚本的第一行**调用 :func:`setup_console`。
"""

from __future__ import annotations

import sys


def setup_console() -> None:
    """把 stdout/stderr 切到 UTF-8。重复调用无害。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            # 流不可重配置（比如已被重定向成别的对象）就算了，
            # 中文乱码比让程序起不来要好。
            pass
