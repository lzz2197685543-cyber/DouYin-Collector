"""Playwright 浏览器外壳：只负责"开一个像真人的浏览器"和关掉它，不掺业务。

为什么用 **持久化 Profile**（``launch_persistent_context``）而不是每次
``launch() + new_context()``：

* 抖音的登录态不只在 Cookie 里，还有 ``localStorage`` / ``IndexedDB`` 里的一堆
  passport 状态。只存 ``cookies.json`` 的话，某些情况下 Cookie 带上了但页面仍
  认为没登录；
* Profile 是浏览器自己落盘的，就算程序在"扫码成功但还没写快照"的那两秒被关掉，
  下次打开通常还是登录着的。

代价是这个目录不能同时被两个进程用（Chrome 单实例机制会直接退出），所以
:func:`launch` 失败时会给出明确的"Profile 被占用"提示，而不是让调用方去猜。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional

from config.setting import BROWSER_ARGS, DEFAULT_BROWSER_CHANNEL, PAGE_LOAD_TIMEOUT_MS, VIEWPORT
from utils.logger import get_logger
from utils.paths import PROFILE_DIR, ensure_dir

log = get_logger("douyin_browser")

#: 页面加载前注入。目的是让几个最常被检测的指纹点回到"正常浏览器"的样子。
#: 只做最小改动 —— 改动越多，特征越独特，反而更容易被认出来。
STEALTH_JS = r"""
(() => {
    // 1. 自动化标志位。Playwright 默认会留 true。
    Object.defineProperty(navigator, 'webdriver', { get: () => undefined });

    // 2. 语言列表不能是空数组（无头环境常见）。
    if (!navigator.languages || navigator.languages.length === 0) {
        Object.defineProperty(navigator, 'languages', { get: () => ['zh-CN', 'zh'] });
    }

    // 3. 插件列表：真实 Chrome 至少有 PDF 那几个。
    Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });

    // 4. window.chrome 缺失是最廉价的 Bot 判据之一。
    if (!window.chrome) { window.chrome = { runtime: {} }; }
})();
"""


@dataclass
class BrowserSession:
    """一个开着的浏览器。用完必须 ``close()``，否则 Chrome 进程会挂在那儿
    锁住 Profile 目录，下次启动直接失败。"""

    context: Any
    page: Any
    playwright: Any
    channel: str
    profile_dir: Path

    def cookie_records(self) -> List[dict]:
        """浏览器里的全部 Cookie（含 domain/path/expires，不是裸 name-value）。"""
        return self.context.cookies()

    def cookie_map(self) -> dict:
        return {c["name"]: c["value"] for c in self.cookie_records() if c.get("name")}

    def goto(self, url: str) -> None:
        # 抖音首页的 ``networkidle`` 基本等不到（一直在轮询/上报），
        # 所以只用 domcontentloaded，剩下的交给业务自己等元素。
        self.page.goto(url, wait_until="domcontentloaded", timeout=PAGE_LOAD_TIMEOUT_MS)

    def close(self) -> None:
        """关浏览器。每一步单独 try：关一半失败不该影响后面的清理。"""
        for step, fn in (
            ("context", lambda: self.context.close()),
            ("playwright", lambda: self.playwright.stop()),
        ):
            try:
                fn()
            except Exception as exc:  # noqa: BLE001 —— 收尾失败只记录，不抛
                log.warning(f"关闭 {step} 失败：{exc}")


def _channel_order(channel: Optional[str]) -> List[Optional[str]]:
    """按优先级给出要尝试的内核。

    默认先试本机 Chrome（指纹最自然），失败再退回 Playwright 自带 Chromium。
    显式指定 ``"chromium"`` 时就不折腾，直接用自带的。
    """
    wanted = (channel or DEFAULT_BROWSER_CHANNEL or "").strip().lower()
    if wanted in ("", "chromium", "bundled"):
        return [None]
    if wanted == "chrome":
        # None 放在最后：channel 启动失败（本机没装 Chrome / 版本太旧）时兜底
        return ["chrome", None]
    # 用户填了别的 channel（如 msedge / chrome-beta），尊重它，但仍然兜底
    return [wanted, None]


def launch(
    *,
    headless: bool = False,
    profile: str = "default",
    channel: Optional[str] = None,
    slow_mo: int = 0,
) -> BrowserSession:
    """开一个持久化浏览器。

    :param profile: Profile 子目录名。以后要支持多账号时按账号名分开，
        不同 Profile 之间登录态互不影响。
    :param channel: ``chrome``（本机 Chrome）/ ``chromium``（自带）/ ``None``（用配置默认）。
    :raises RuntimeError: 所有内核都起不来，通常是 Profile 被另一个进程占着。
    """
    from playwright.sync_api import sync_playwright

    profile_dir = ensure_dir(PROFILE_DIR / profile)
    playwright = sync_playwright().start()

    errors: List[str] = []
    for chan in _channel_order(channel):
        label = chan or "chromium(bundled)"
        kwargs = dict(
            user_data_dir=str(profile_dir),
            headless=headless,
            viewport=VIEWPORT,
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
            args=list(BROWSER_ARGS),
            # 这个默认参数会让地址栏出现"正受到自动测试软件控制"，删掉更像真人
            ignore_default_args=["--enable-automation"],
            slow_mo=slow_mo,
        )
        if chan:
            kwargs["channel"] = chan
        try:
            context = playwright.chromium.launch_persistent_context(**kwargs)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{label}: {exc}")
            log.warning(f"用 {label} 启动失败，尝试下一个内核：{exc}")
            continue

        context.add_init_script(STEALTH_JS)
        context.set_default_timeout(PAGE_LOAD_TIMEOUT_MS)

        # 持久化 Profile 启动后通常会自带一个空白页，用它就行；
        # 万一没有（Profile 被清过）就新建一个。
        pages = context.pages
        page = pages[0] if pages else context.new_page()

        log.info(f"浏览器已启动：{label}，Profile={profile_dir}")
        return BrowserSession(
            context=context,
            page=page,
            playwright=playwright,
            channel=label,
            profile_dir=profile_dir,
        )

    playwright.stop()
    detail = " | ".join(errors) or "未知原因"
    raise RuntimeError(
        "浏览器启动失败，所有内核都试过了。" + detail + "\n"
        f"如果提示 Profile 被占用，先关掉已经打开的抖音采集窗口，或删除 {profile_dir} 下的 "
        "SingletonLock 文件。"
    )
