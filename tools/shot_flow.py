"""重截 搜索页 / 搜索结果页（真实搜索一次，约 30 秒）。

博主作品页（带数据）由 tools/gui_smoke.py 生成 shot_blogger.png。

    python tools/shot_flow.py

只截界面，不动数据：搜索会导出一份 CSV 到 ``data/exports/搜索_电商agent``（正常产物）。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils.console import setup_console  # noqa: E402

setup_console()

KEYWORD = "电商agent"


def shot(app, name: str) -> None:
    from PIL import ImageGrab

    app.update()
    app.update_idletasks()
    time.sleep(0.5)
    x, y = app.winfo_rootx(), app.winfo_rooty()
    path = ROOT / "docs" / name
    ImageGrab.grab(
        bbox=(x, y, x + app.winfo_width(), y + app.winfo_height())
    ).save(path)
    print(f"截图：{path}")


def main() -> int:
    import tkinter.messagebox as mb

    mb.showinfo = lambda *a, **k: None
    mb.showwarning = lambda *a, **k: None
    mb.showerror = lambda *a, **k: None
    mb.askyesno = lambda *a, **k: True

    from gui import theme
    from gui.app import DouyinApp

    app = DouyinApp()
    app.geometry("1320x860+40+30")
    app.update()
    if theme._THEME_MODE != "dark":
        app.toggle_theme()
        app.update()

    # 2) 搜索页
    app.open_crawl("search")
    app.update()
    shot(app, "shot_search.png")

    # 3) 真搜一次，把结果页撑起来
    session = None
    try:
        from datetime import datetime

        from core.api import DouyinApi
        from core.browser import launch
        from services.blogger.job import CrawlOutcome
        from services.blogger.table_store import export as export_table, safe_name
        from services.search import SearchService
        from utils.paths import EXPORT_DIR

        session = launch(headless=True)
        api = DouyinApi(session)
        api.open_home()
        bundle = SearchService(api).search(KEYWORD, "general", limit=24)
        folder = EXPORT_DIR / f"搜索_{safe_name(KEYWORD)}"
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = export_table(
            bundle.videos, None, fmt="csv", out_dir=folder,
            filename=f"搜索_{safe_name(KEYWORD)}_{stamp}.csv",
        )
        outcome = CrawlOutcome(
            ok=True, keyword=KEYWORD, videos=bundle.videos, pages=bundle.pages,
            export_path=path, api_summary=api.summary(),
        )
        print(f"搜索结果：{len(bundle.videos)} 条 / {bundle.pages} 页 → {path}")
        app.result_page.switch_context("search")
        app.result_page.set_outcome(outcome)
        app.open_crawl("search")
        cp = app._pages["crawl"]
        cp.c_count.set(f"{len(bundle.videos)} 条")
        cp.c_page.set(f"{bundle.pages} 页")
        cp.c_time.set("5 秒")
        app.update()
        time.sleep(0.5)
        shot(app, "shot_result_search.png")
    except Exception as exc:  # noqa: BLE001
        print(f"⛔ 真实搜索失败，保留旧截图：{type(exc).__name__}: {exc}")
        app.destroy()
        return 1
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:  # noqa: BLE001
                pass

    app.destroy()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
