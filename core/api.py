"""抖音接口传输层：**在登录页的上下文里发请求**。

为什么不是 ``requests``：

2026-12 实测，抖音 Web 接口的网关换成了 ArgusSecurityPlugin，除了老的 ``a_bogus``
还多要一个 ``x-secsdk-web-signature``（32 位 hex，逐请求计算，参数顺序敏感）。
消融实验（``js_reverse_cache/recon/p1/replay_diff_result.json``）：

    原样重放                         200 / 18 条
    去掉 x-secsdk-web-signature      403 Signature Not Found
    去掉 msToken                     403 Sign Invalid
    只带老 a_bogus                   403 Signature Not Found

这个签名由页面里的 secsdk 在 fetch/XHR 挂钩时算出来，**函数带内部状态**，直接调
``window.use('webSignUrl')`` 复现会得到 ``Sign Invalid``（见 ``signature_compare.json``）。
复刻它不划算，而且抖音改一次就要重来。

所以这里换成最稳的一种做法：**把请求交给页面自己发**。
``fetch()`` 一进页面，BDMS 和 secsdk 的钩子就会照常把 URL 改写、补签名、补 msToken，
我们只管拿响应。签名体系怎么演进都跟我们无关。

代价是每次请求要过一次浏览器桥（实测 0.5~0.6 秒/页）。一个博主十几页，
十几秒内抓完，完全可接受。
"""

from __future__ import annotations

import json
import random
import threading
import time
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlencode

from config import setting
from core.browser import BrowserSession
from utils.logger import get_logger

log = get_logger("douyin_api")


class ApiError(RuntimeError):
    """接口调用失败。``kind`` 用来区分该重试还是该停。"""

    kind = "api"

    def __init__(self, message: str, *, detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


class RiskControlError(ApiError):
    """被风控拦下了（验证码页 / Blocked / 空列表）。这类错误重试没用，要降速或换时间。"""

    kind = "risk"


class SessionExpiredError(ApiError):
    """登录态在抓取过程中失效。"""

    kind = "auth"


#: 页面里执行的 fetch。返回原文而不是对象：Python 侧解析能拿到更完整的报错。
_FETCH_JS = """
async (payload) => {
    const {url, timeoutMs} = payload;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs || 30000);
    try {
        const t0 = performance.now();
        const resp = await fetch(url, {
            method: 'GET',
            credentials: 'include',
            headers: {'accept': 'application/json, text/plain, */*'},
            signal: controller.signal,
        });
        const text = await resp.text();
        return {
            ok: true,
            status: resp.status,
            len: text.length,
            ms: Math.round(performance.now() - t0),
            text: text,
        };
    } catch (e) {
        return {ok: false, error: String((e && e.message) || e)};
    } finally {
        clearTimeout(timer);
    }
}
"""

#: 判断页面里的 hooks 是否就绪。BDMS 和 secsdk 都是异步初始化的，太早发请求会拿到无签名的结果。
_READY_JS = """
() => {
    try { return typeof window.use === 'function'
        && typeof window.use('webSignUrl') === 'function'; } catch (e) { return false; }
}
"""


class DouyinApi:
    """抖音接口客户端。复用同一个浏览器页面，串行发请求。"""

    def __init__(
        self,
        session: BrowserSession,
        *,
        min_interval: float = 1.2,
        jitter: float = 0.8,
        timeout_ms: int = 30000,
        on_event: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.session = session
        self.page = session.page
        self.min_interval = min_interval
        self.jitter = jitter
        self.timeout_ms = timeout_ms
        self.on_event = on_event
        self._last_at = 0.0
        self._lock = threading.Lock()
        self._ready = False
        self.stats = {"requests": 0, "bytes": 0, "total_ms": 0}

    # ------------------------------------------------------------------ 准备

    def _emit(self, text: str) -> None:
        log.info(text)
        if self.on_event:
            try:
                self.on_event(text)
            except Exception:  # noqa: BLE001
                pass

    def open(self, sec_uid: str, *, wait_ms: int = 15000) -> None:
        """打开博主主页，等签名 hook 就绪。

        为什么要先开页面：secsdk 只在抖音自己的页面里初始化，签名 hook 也是那时挂上的。
        直接对空白页 fetch 会绕过它，于是又回到 403。
        """
        self.page.goto(
            setting.USER_URL_TMPL.format(sec_uid=sec_uid),
            wait_until="domcontentloaded",
            timeout=setting.PAGE_LOAD_TIMEOUT_MS,
        )
        self.wait_ready(wait_ms)

    def open_video(self, aweme_id: str, *, wait_ms: int = 15000) -> None:
        """打开视频播放页。

        抓评论用这个入口：视频页会建立 ``uifid`` 上下文（评论区加载本身就要它），
        从空白页直接打评论接口会被 ``Blocked by ArgusSecurityPlugin Uifid Not Found`` 拒掉。
        """
        self.page.goto(
            setting.VIDEO_URL_TMPL.format(aweme_id=aweme_id),
            wait_until="domcontentloaded",
            timeout=setting.PAGE_LOAD_TIMEOUT_MS,
        )
        # 视频页的评论区是自己滚出来的，多等一会儿，别急着打接口
        self.page.wait_for_timeout(3000)
        self.wait_ready(wait_ms)

    def open_home(self, *, wait_ms: int = 2500) -> None:
        """打开首页，只为了建立签名上下文（搜博主时用，不需要任何 ID）。

        注意：首页的 ``window.use('webSignUrl')`` 探测通常是**失败**的，
        但搜索接口照样能正常签名 —— 所以这里不长时间等 hook，等两秒就够。
        """
        self.page.goto(
            setting.HOME_URL,
            wait_until="domcontentloaded",
            timeout=setting.PAGE_LOAD_TIMEOUT_MS,
        )
        self.page.wait_for_timeout(2000)
        self.wait_ready(wait_ms)

    def wait_ready(self, timeout_ms: int = 15000) -> bool:
        if self._ready:
            return True
        deadline = time.time() + timeout_ms / 1000
        while time.time() < deadline:
            try:
                if self.page.evaluate(_READY_JS):
                    self._ready = True
                    return True
            except Exception:  # noqa: BLE001
                pass
            self.page.wait_for_timeout(500)
        self._emit("⚠️ 签名 hook 未就绪，继续尝试（可能拿到 403）")
        return False

    # ------------------------------------------------------------------ 限速

    def _throttle(self) -> None:
        """两次请求之间随机间隔。抖音对固定节奏特别敏感，随机化是必要的。"""
        with self._lock:
            gap = time.time() - self._last_at
            need = self.min_interval + random.uniform(0, self.jitter)
            if gap < need:
                time.sleep(need - gap)
            self._last_at = time.time()

    # ------------------------------------------------------------------ 核心

    def get_json(self, path: str, params: Dict[str, Any], *, retries: int = 3) -> Dict[str, Any]:
        """发一个 GET，返回解析后的 JSON。"""
        query = urlencode({k: v for k, v in params.items() if v is not None})
        url = f"{path}?{query}" if query else path

        last_error: Optional[Exception] = None
        for attempt in range(1, retries + 1):
            self._throttle()
            result = self.page.evaluate(_FETCH_JS, {"url": url, "timeoutMs": self.timeout_ms})

            if not result.get("ok"):
                last_error = ApiError(f"页面 fetch 异常：{result.get('error')}")
                log.warning(f"第 {attempt} 次请求异常：{result.get('error')}")
                time.sleep(1.5 * attempt)
                continue

            status = result.get("status", 0)
            text = result.get("text", "")
            self.stats["requests"] += 1
            self.stats["bytes"] += len(text)
            self.stats["total_ms"] += int(result.get("ms") or 0)

            if status != 200:
                detail = text[:200]
                if "Blocked by" in detail or status in (401, 403):
                    # 403 落到这里基本只有两种可能：风控，或者签名 hook 还没挂上。
                    # 第二种重试一下常常就好了，所以不立刻判死。
                    last_error = RiskControlError(f"HTTP {status}：{detail}", detail=detail)
                else:
                    last_error = ApiError(f"HTTP {status}：{detail}", detail=detail)
                log.warning(f"第 {attempt} 次 HTTP {status}：{detail[:80]}")
                time.sleep(2.0 * attempt)
                continue

            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                last_error = ApiError(f"响应不是 JSON（{len(text)} 字节）", detail=text[:300])
                log.warning(f"第 {attempt} 次响应非 JSON")
                continue

            code = data.get("status_code")
            if code not in (0, None):
                message = str(data.get("status_msg") or "")
                if code in (8, 2154) or "登录" in message or "login" in message.lower():
                    raise SessionExpiredError(f"登录态失效（status_code={code} {message}）")
                last_error = ApiError(f"status_code={code} {message}")
                time.sleep(1.5 * attempt)
                continue

            return data

        raise last_error or ApiError("请求失败")

    def get_text(self, path: str, params: Dict[str, Any], *, retries: int = 3) -> str:
        """发一个 GET，返回**原始文本**（流式接口不是标准 JSON，解析交给调用方）。"""
        query = urlencode({k: v for k, v in params.items() if v is not None})
        url = f"{path}?{query}" if query else path

        last_error: Optional[Exception] = None
        for attempt in range(1, retries + 1):
            self._throttle()
            result = self.page.evaluate(_FETCH_JS, {"url": url, "timeoutMs": self.timeout_ms})
            if not result.get("ok"):
                last_error = ApiError(f"页面 fetch 异常：{result.get('error')}")
                log.warning(f"第 {attempt} 次请求异常：{result.get('error')}")
                time.sleep(1.5 * attempt)
                continue

            status = result.get("status", 0)
            text = result.get("text", "")
            self.stats["requests"] += 1
            self.stats["bytes"] += len(text)
            self.stats["total_ms"] += int(result.get("ms") or 0)

            if status != 200:
                detail = text[:200]
                if "Blocked by" in detail or status in (401, 403):
                    last_error = RiskControlError(f"HTTP {status}：{detail}", detail=detail)
                else:
                    last_error = ApiError(f"HTTP {status}：{detail}", detail=detail)
                log.warning(f"第 {attempt} 次 HTTP {status}：{detail[:80]}")
                time.sleep(2.0 * attempt)
                continue
            return text

        raise last_error or ApiError("请求失败")

    # ------------------------------------------------------------------ 便捷方法

    def post_list(self, sec_uid: str, cursor: str = "0", count: int = 18) -> Dict[str, Any]:
        """作者作品列表（游标翻页）。参数只给业务需要的部分，签名参数由页面自己补。"""
        params = {
            "device_platform": "webapp",
            "aid": "6383",
            "channel": "channel_pc_web",
            "sec_user_id": sec_uid,
            "max_cursor": cursor,
            "locate_query": "false",
            "show_live_replay_strategy": "1",
            "need_time_list": "1",
            "time_list_query": "0",
            "whale_cut_token": "",
            "cut_version": "1",
            "count": count,
            "publish_video_strategy_type": "2",
            "from_user_page": "1",
            "update_version_code": "170400",
            "pc_client_type": "1",
            "pc_libra_divert": "Windows",
            "support_h265": "1",
            "support_dash": "0",
            "cpu_core_num": "16",
            "version_code": "290100",
            "version_name": "29.1.0",
            "cookie_enabled": "true",
            "screen_width": "1280",
            "screen_height": "800",
            "browser_language": "zh-CN",
            "browser_platform": "Win32",
            "browser_name": "Chrome",
            "browser_online": "true",
            "engine_name": "Blink",
            "os_name": "Windows",
            "os_version": "10",
            "device_memory": "16",
            "platform": "PC",
            "downlink": "1.45",
            "effective_type": "4g",
            "round_trip_time": "100",
        }
        return self.get_json(setting.POST_API, params)

    def profile(self, sec_uid: str) -> Dict[str, Any]:
        """作者主页信息。"""
        params = {
            "device_platform": "webapp",
            "aid": "6383",
            "channel": "channel_pc_web",
            "sec_user_id": sec_uid,
            "publish_video_strategy_type": "2",
            "update_version_code": "170400",
            "pc_client_type": "1",
            "pc_libra_divert": "Windows",
            "version_code": "290100",
            "version_name": "29.1.0",
            "cookie_enabled": "true",
            "platform": "PC",
            "downlink": "1.45",
            "effective_type": "4g",
            "round_trip_time": "100",
        }
        return self.get_json(setting.PROFILE_API, params)

    def comments(self, aweme_id: str, cursor: str = "0", count: int = 20) -> Dict[str, Any]:
        """一级评论。"""
        params = {
            "device_platform": "webapp",
            "aid": "6383",
            "channel": "channel_pc_web",
            "aweme_id": aweme_id,
            "cursor": cursor,
            "count": count,
            "item_type": "0",
            "update_version_code": "170400",
            "pc_client_type": "1",
            "version_code": "290100",
            "version_name": "29.1.0",
            "cookie_enabled": "true",
            "platform": "PC",
            "downlink": "1.45",
            "effective_type": "4g",
            "round_trip_time": "100",
        }
        return self.get_json(setting.COMMENT_API, params)

    # -------------------------------------------------------------- 搜索上下文
    def web_context_params(self) -> Dict[str, str]:
        """页面每次请求都会带的风控指纹参数。

        `verifyFp` / `fp` 就是 cookie 里的 `s_v_web_id`；`webid` 拿得到就带。
        少了这两个，搜索接口偶尔会返回 `search_nil_info.search_nil_type =
        "verify_check"` —— 这不是没有结果，是**被风控要求验证**了
        （`recon/p3` 里实测：不带时同一会话连搜几次就开始全是空块）。
        """
        try:
            cookies = self.session.cookie_map()
        except Exception:  # noqa: BLE001 —— 拿不到就不带，别影响主流程
            cookies = {}
        verify = cookies.get("s_v_web_id", "")
        return {"verifyFp": verify, "fp": verify, "webid": cookies.get("webid", "")}

    @staticmethod
    def new_search_id() -> str:
        """按页面格式造一个 `search_id`：`YYYYMMDDHHMMSS` + 16 位大写十六进制。"""
        import random
        import time as _time

        stamp = _time.strftime("%Y%m%d%H%M%S")
        tail = "".join(random.choice("0123456789ABCDEF") for _ in range(16))
        return stamp + tail

    def detail(self, aweme_id: str) -> Dict[str, Any]:
        """单条作品详情。返回 ``aweme_detail``（播放直链、评论总数、点赞收藏都在里面）。

        为什么单视频下载要专门开一次详情请求：主页列表里那条作品的 ``play_addr``
        带时效签名，隔天就下不动；下载前现取一次最稳。

        必须**先打开过视频页**（``open_video``）建立 uifid 上下文，否则会 403。
        """
        params = dict(setting.DETAIL_PARAMS)
        params["aweme_id"] = aweme_id
        return self.get_json(setting.DETAIL_API, params)

    def summary(self) -> str:
        """一行性能摘要，给日志和 GUI 状态栏用。"""
        n = max(1, self.stats["requests"])
        avg = self.stats["total_ms"] / n
        mb = self.stats["bytes"] / 1024 / 1024
        return f"请求 {self.stats['requests']} 次，平均 {avg:.0f} ms，共 {mb:.1f} MB"
