"""抖音站点常量。

原则：**会变的字符串全部放这里**。抖音前端改版频繁的是 class 名（带构建哈希），
所以选择器一律优先用 ``data-e2e`` 属性和产品文案，实在没有才退回 class。
每次改版只需要动这一个文件。
"""

from __future__ import annotations

# --------------------------------------------------------------------- 站点
HOME_URL = "https://www.douyin.com/"
USER_URL_TMPL = "https://www.douyin.com/user/{sec_uid}"
VIDEO_URL_TMPL = "https://www.douyin.com/video/{aweme_id}"

# --------------------------------------------------------------------- 接口
#: 作者作品列表（游标翻页）
POST_API = "/aweme/v1/web/aweme/post/"
#: 他人主页信息
PROFILE_API = "/aweme/v1/web/user/profile/other/"
#: 一级评论
COMMENT_API = "/aweme/v1/web/comment/list/"
#: 评论回复
COMMENT_REPLY_API = "/aweme/v1/web/comment/list/reply/"
#: 综合搜索（能搜到用户、视频、直播混合结果）
SEARCH_API = "/aweme/v1/web/general/search/single/"
#: 综合搜索首屏（SSE 流式）。用户卡片常常**只在流式首屏**里出现，
#: 用 single 翻页可能一页都碰不到（搜中文昵称时实测如此）。
SEARCH_STREAM_API = "/aweme/v1/web/general/search/stream/"
#: 搜索框联想词（能直接联想出博主，比综合搜索轻）
SEARCH_SUG_API = "/aweme/v1/web/search/sug/"
#: 直播搜索。搜索页四个页签里，只有"直播"有独立且**可调通**的接口；
#: "视频/用户"两个页签的参数（search_channel / type）实测被服务端忽略，
#: 详见 services/search/models.py 顶部说明。
LIVE_SEARCH_API = "/aweme/v1/web/live/search/"
#: 单条作品详情。拿到播放直链（单视频下载）、评论总数、点赞收藏等。
#: 需要先打开过视频页（uifid 上下文），否则会 403 / 空数据。
DETAIL_API = "/aweme/v1/web/aweme/detail/"

API_HOST = "https://www.douyin.com"

# ------------------------------------------------------------------ 搜索参数
#: 搜索接口的固定参数。**这些值是从真实请求里抄下来的**（见
#: ``js_reverse_cache/recon/p3/search_requests.txt``），不是猜的：
#: 少一个 ``list_type`` 或 ``query_correct_type``，服务端会返回"没有用户"的空结果。
#:
#: 其中 ``version_code=190600`` 对应「精选」站（jingxuan），和主页接口的 290100 不同；
#: 用主页的版本号调搜索会拿不到用户块 —— 这是踩过的坑，别"统一"掉。
SEARCH_PARAMS = {
    "device_platform": "webapp",
    "aid": "6383",
    "channel": "channel_pc_web",
    "pc_client_type": "1",
    "version_code": "190600",
    "version_name": "19.6.0",
    "cookie_enabled": "true",
    "platform": "PC",
    "downlink": "10",
    "effective_type": "4g",
    "round_trip_time": "0",
    "browser_language": "zh-CN",
    "browser_name": "Chrome",
    "browser_online": "true",
    "browser_platform": "Win32",
    "browser_version": "157.0.0.0",
    "engine_name": "Blink",
    "engine_version": "157.0.0.0",
    "os_name": "Windows",
    "os_version": "10",
    "cpu_core_num": "16",
    "device_memory": "16",
    "screen_width": "1280",
    "screen_height": "800",
    "pc_libra_divert": "Windows",
    "support_dash": "1",
    "support_h265": "1",
    "update_version_code": "170400",
    "search_channel": "aweme_general",
    "search_source": "normal_search",
    "query_correct_type": "1",
    "is_filter_search": "0",
    "list_type": "single",
    "enable_history": "1",
    "disable_rs": "0",
    "pc_search_top_1_params": '{"enable_ai_search_top_1":1}',
}

#: 搜索里的用户块类型。``data`` 是个混合数组，``type == 4`` 的块里才有用户列表。
SEARCH_USER_BLOCK_TYPE = 4

#: 作品详情接口的固定参数。**从真实请求抄的**（``recon/p3/probe_comment_total_detail.py``
#: 实测能拿到 ``aweme_detail.video.play_addr.url_list`` 三条直链）。
#: 注意：必须**先打开过视频页**（``api.open_video``）建立 uifid 上下文，否则 403。
DETAIL_PARAMS = {
    "aid": "6383",
    "channel": "channel_pc_web",
    "pc_client_type": "1",
    "pc_libra_divert": "Windows",
    "version_code": "190600",
    "version_name": "19.6.0",
    "counter_type": "5",
    "cookie_enabled": "true",
    "screen_width": "1920",
    "screen_height": "1080",
    "browser_language": "zh-CN",
    "browser_platform": "Win32",
    "browser_name": "Chrome",
    "browser_version": "131.0.0.0",
    "browser_online": "true",
    "engine_name": "Blink",
    "engine_version": "131.0.0.0",
    "os_name": "Windows",
    "os_version": "10",
    "cpu_core_num": "12",
    "device_memory": "8",
    "platform": "PC",
    "downlink": "10",
    "effective_type": "4g",
    "round_trip_time": "50",
}

# --------------------------------------------------------------------- Cookie
#: 有这几个之一才算**登录**。ttwid/msToken 是设备级 Cookie，未登录也有，
#: 拿它们当登录判据是历史上最常见的误判。
AUTH_COOKIE_NAMES = ("sessionid", "sessionid_ss", "sid_tt")

#: 签名会覆盖的 Cookie。缺了不影响请求发出去，但会影响签名被接受的概率，
#: 所以登录后一并存进快照，抓取时按原顺序带上。
SIGN_COOKIE_NAMES = (
    "ttwid",
    "msToken",
    "odin_tt",
    "UIFID",
    "uifid",
    "s_v_web_id",
    "__ac_nonce",
    "__ac_signature",
    "__security_mc_1_s_sdk_sign_data_key_web_protect",
    "__security_mc_1_s_sdk_cert_key",
    "__security_mc_1_s_sdk_crypt_sdk",
    "bd_ticket_guard_client_data",
    "bd_ticket_guard_client_data_v2",
)

#: 登录态 Cookie 的有效期（秒）兜底值。抖音实际下发 sid_guard 里带 5184000（60 天），
#: 拿不到 expires 时按 7 天算，宁可早一点提示重登，也不要带着死 Cookie 抓一晚上。
DEFAULT_COOKIE_TTL = 7 * 24 * 3600

# --------------------------------------------------------------------- 登录页
#: 顶栏「登录」按钮。按优先级尝试，命中第一个即可。
LOGIN_BUTTON_SELECTORS = (
    'div[data-e2e="login-button"]',
    'button[data-e2e="login-button"]',
    'xpath=//*[@id="login-button"]',
    'xpath=//div[contains(text(),"登录") and not(contains(text(),"登录后"))]',
)

#: 登录成功后才出现的元素。DOM 判据只做**二次确认**，主判据是 Cookie ——
#: 抖音的登录面板有"已登录但面板还没关"的中间态，只看 DOM 会误判。
LOGGED_IN_SELECTORS = (
    'img[data-e2e="user-avatar"]',
    'div[data-e2e="user-avatar"]',
    'a[data-e2e="user-avatar"]',
    'div[data-e2e="user-info"]',
)

#: 登录面板容器，点开「登录」后等它出现，说明二维码已经能扫了。
LOGIN_PANEL_SELECTORS = (
    'div[data-e2e="login-panel"]',
    '#login-panel-new',
    'div[class*="login-panel"]',
    'div[id*="login-panel"]',
)

# --------------------------------------------------------------------- 超时
#: 人扫码要多久就给多久。默认 5 分钟，够慢吞吞找手机了。
LOGIN_TIMEOUT_S = 300
#: 轮询登录态的间隔
LOGIN_POLL_S = 1.5
#: 页面首屏等待（``networkidle`` 在抖音首页经常等不到，只用 domcontentloaded + 固定等待）
PAGE_LOAD_TIMEOUT_MS = 45_000
HOME_SETTLE_S = 3.0

# --------------------------------------------------------------------- 浏览器
#: 持久化 Profile 用哪个内核。``chrome`` = 本机真实 Chrome（指纹最自然），
#: 本机没装时自动退回 Playwright 自带 Chromium。
DEFAULT_BROWSER_CHANNEL = "chrome"
VIEWPORT = {"width": 1280, "height": 800}

#: 起浏览器时带的反自动化参数。``--disable-blink-features=AutomationControlled``
#: 是能让 ``navigator.webdriver`` 不为 true 的关键一条，别删。
BROWSER_ARGS = (
    "--disable-blink-features=AutomationControlled",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-infobars",
    "--lang=zh-CN",
    "--window-size=1280,860",
)
