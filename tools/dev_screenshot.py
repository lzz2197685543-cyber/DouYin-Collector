"""开发期截图工具：把 GUI 跑起来拍一张，用来检查视觉效果。

    python tools/dev_screenshot.py docs/shot.png --wait 8

要点：直接 ``ImageGrab.grab()`` 抓的是整个桌面，Tk 窗口经常被别的窗口挡在后面。
所以先用 Win32 API 按标题找到窗口、置顶、读出它的矩形，再只截那一块。
"""

from __future__ import annotations

import argparse
import ctypes
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WINDOW_TITLE_PART = "抖音博主视频采集"
LOG_PATH = ROOT / "docs" / "_gui_stderr.log"

user32 = ctypes.windll.user32


def find_window(part: str) -> int:
    """按标题片段找顶层窗口。"""
    result = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _lparam):
        length = user32.GetWindowTextLengthW(hwnd)
        if length:
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            if part in buffer.value and user32.IsWindowVisible(hwnd):
                result.append(hwnd)
        return True

    user32.EnumWindows(callback, 0)
    return result[0] if result else 0


def focus(hwnd: int) -> None:
    SW_RESTORE = 9
    user32.ShowWindow(hwnd, SW_RESTORE)
    # SetForegroundWindow 在跨进程时会被拒绝，先 ALT 一拍解锁前台权限
    user32.keybd_event(0x12, 0, 0, 0)
    user32.SetForegroundWindow(hwnd)
    user32.keybd_event(0x12, 0, 2, 0)
    user32.BringWindowToTop(hwnd)
    time.sleep(0.8)


def rect_of(hwnd: int) -> tuple[int, int, int, int]:
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("out", nargs="?", default=str(ROOT / "docs" / "shot.png"))
    parser.add_argument("--wait", type=float, default=8.0)
    args = parser.parse_args()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)

    log_file = open(LOG_PATH, "w", encoding="utf-8", errors="replace")
    import os

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "main.py")],
        cwd=str(ROOT),
        stdout=log_file,
        stderr=log_file,
        env=env,
    )
    try:
        deadline = time.time() + args.wait
        hwnd = 0
        while time.time() < deadline:
            hwnd = find_window(WINDOW_TITLE_PART)
            if hwnd:
                break
            if proc.poll() is not None:
                print("⛔ 界面进程已退出，看 docs/_gui_stderr.log")
                return 2
            time.sleep(0.4)

        if not hwnd:
            print("⛔ 没找到窗口（可能启动失败，看 docs/_gui_stderr.log）")
            return 2

        focus(hwnd)
        time.sleep(1.2)

        from PIL import ImageGrab

        box = rect_of(hwnd)
        image = ImageGrab.grab(bbox=box)
        image.save(out)
        print(f"已保存 {out} ({image.size[0]}x{image.size[1]})")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        log_file.close()


if __name__ == "__main__":
    raise SystemExit(main())
