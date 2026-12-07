"""项目里的路径全部从这里取，别在业务代码里写相对路径。

历史上踩过的坑（sd14 其他项目）：用 ``"./data/xx.json"`` 这种相对路径，从 GUI 里
双击启动时 cwd 是 exe 所在目录，从命令行启动时是项目根，于是同一个程序在两种启动
方式下读写到的是**两个不同的文件**，表现成"登录了但下次还要扫"。
所以这里统一按 ``__file__`` 算绝对路径。
"""

from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path

#: 项目根目录：源码运行时是 <root>；PyInstaller 打包后是 exe 所在目录。
#: 这样便携版的数据、日志、模型都跟着 exe 走，不写进 C 盘用户目录。
if getattr(sys, "frozen", False):
    ROOT = Path(sys.executable).resolve().parent
else:
    ROOT = Path(__file__).resolve().parent.parent

#: 数据目录：登录态、导出文件、界面偏好
DATA_DIR = ROOT / "data"

#: 登录态目录。抖音只有一个账号位，所以直接按平台建一层，不再分账号名。
SESSION_DIR = DATA_DIR / "sessions" / "douyin"

#: Playwright 持久化浏览器 Profile。扫码登录的登录态浏览器自己也会存一份，
#: 比只有 cookies.json 更抗"还没落盘就被关掉"。
PROFILE_DIR = SESSION_DIR / "chrome_data"

#: 导出的表格/JSON
EXPORT_DIR = DATA_DIR / "exports"

#: 日志
LOG_DIR = ROOT / "logs"

#: 逆向证据（BDMS 原件、固定向量、netlog）。**不进 git，也不许写到临时目录。**
CACHE_DIR = ROOT / "js_reverse_cache"


def ensure_dir(path: Path) -> Path:
    """建目录并返回它，省掉每处都写两行。"""
    path.mkdir(parents=True, exist_ok=True)
    return path


#: Windows 文件名里不能出现的字符
_BAD_FILENAME = re.compile(r'[\\/:*?"<>|]')

#: Windows 保留设备名，不能直接当文件名
_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def safe_filename(text: str, *, fallback: str = "未命名", limit: int = 40) -> str:
    """把任意标题/昵称变成合法文件名（Windows 和 macOS 都能落盘）。

    尤其要处理从抖音描述里带出来的控制字符：``\\n`` / ``\\r`` / ``\\t`` 在 Windows
    文件名里是非法的，直接写会抛 ``OSError: [Errno 22] Invalid argument``。
    """
    chars = []
    for ch in str(text or ""):
        if ch in "\r\n\t\v\f":
            chars.append(" ")
            continue
        if unicodedata.category(ch) in ("Cc", "Cf"):  # 其它控制/零宽字符直接丢
            continue
        chars.append(ch)
    cleaned = _BAD_FILENAME.sub("_", "".join(chars))
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned:
        return fallback
    if cleaned.split(".")[0].upper() in _RESERVED_NAMES:
        cleaned = "_" + cleaned
    cleaned = cleaned[:limit].rstrip(" .")
    return cleaned or fallback
