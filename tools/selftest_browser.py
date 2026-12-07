"""浏览器自检：只验证"能不能开出一个正常的抖音页面"，不登录、不抓数据。

排障顺序用：GUI 打不开 / 登录窗口没弹出来 / 报 Profile 被占用，先跑这个。

    python tools/selftest_browser.py
    python tools/selftest_browser.py --headless
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from utils.console import setup_console  # noqa: E402

setup_console()

from config.setting import HOME_URL  # noqa: E402
from core.browser import launch  # noqa: E402
from core.login import _logged_in  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="浏览器自检")
    parser.add_argument("--headless", action="store_true", help="无头模式")
    args = parser.parse_args()

    session = None
    try:
        session = launch(headless=args.headless)
        print(f"✅ 内核：{session.channel}")
        print(f"   Profile：{session.profile_dir}")

        session.goto(HOME_URL)
        session.page.wait_for_timeout(3000)

        title = session.page.title()
        url = session.page.url
        ua = session.page.evaluate("() => navigator.userAgent")
        webdriver = session.page.evaluate("() => navigator.webdriver")

        print(f"✅ 标题：{title}")
        print(f"   地址：{url}")
        print(f"   UA：{ua}")
        print(f"   navigator.webdriver：{webdriver!r}（None / False 才算正常）")
        print(f"   Cookie 条数：{len(session.cookie_records())}")
        print(f"   已登录：{_logged_in(session)}")
        return 0
    except Exception as exc:  # noqa: BLE001 —— 自检脚本就是要打印全部错误
        print(f"⛔ 失败：{exc}")
        return 1
    finally:
        if session is not None:
            session.close()


if __name__ == "__main__":
    raise SystemExit(main())
