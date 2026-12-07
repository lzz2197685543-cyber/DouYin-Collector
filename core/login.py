"""抖音登录：开一个可见浏览器，你扫码，登录态直接落盘。

为什么是扫码而不是账号密码：抖音 Web 端早就不提供密码登录了，只有扫码 / 手机号
验证码两条路。扫码这条对"人机协作"最友好 —— 你在手机上点一下，程序这边不需要
知道任何密码，也不用处理短信验证码。

登录态存两份（这是刻意的，不是冗余）：

* ``data/sessions/douyin/chrome_data/`` —— 浏览器自己的 Profile（localStorage、
  IndexedDB、passport 状态都在里面）；
* ``data/sessions/douyin/cookies.json`` + ``meta.json`` —— 给 ``requests`` 用的
  Cookie 快照。抓取走的是纯 HTTP，不开浏览器，只认这一份。

只要快照还在有效期内，抓取就**不会**开浏览器；快照一过期才需要你重新扫。
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from config import setting
from core.browser import BrowserSession, launch
from utils.logger import get_logger
from utils.paths import SESSION_DIR, ensure_dir

log = get_logger("douyin_login")

SNAPSHOT_PATH = SESSION_DIR / "cookies.json"
META_PATH = SESSION_DIR / "meta.json"

#: 进度回调：GUI 用它把"正在等待扫码"这类状态显示在界面上。
#: 传字符串就行，不需要结构化事件 —— 现在只有一条主线流程。
OnEvent = Optional[Callable[[str], None]]


class LoginError(RuntimeError):
    """登录流程没拿到可用登录态。

    ``needs_human`` 为真表示"卡在需要人操作的一步"（没扫码 / 超时 / 弹了验证），
    上层应该提示用户，而不是当作代码 bug 去重试。
    """

    def __init__(self, message: str, *, needs_human: bool = True) -> None:
        super().__init__(message)
        self.message = message
        self.needs_human = needs_human


# --------------------------------------------------------------------- 小工具


def _emit(on_event: OnEvent, text: str) -> None:
    """同时写日志和回调。回调抛异常不能影响登录主流程（GUI 关了但流程还在跑）。"""
    log.info(text)
    if on_event is not None:
        try:
            on_event(text)
        except Exception:  # noqa: BLE001
            pass


def _write_json(path: Path, data: Any) -> None:
    """原子写：先写 .tmp 再替换。

    登录快照被写坏一次就要重扫一次码，所以这里宁可多一次 rename。
    """
    ensure_dir(path.parent)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        log.warning(f"读取 {path.name} 失败，按空处理：{exc}")
        return default


def _fmt(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


# --------------------------------------------------------------------- 快照读写


def load_records() -> List[dict]:
    """完整的 Cookie 记录（name/value/domain/path/expires/httpOnly/secure）。"""
    data = _read_json(SNAPSHOT_PATH, [])
    return data if isinstance(data, list) else []


def cookie_dict() -> Dict[str, str]:
    """``requests`` 能直接用的 ``{name: value}``。"""
    return {c["name"]: c["value"] for c in load_records() if c.get("name")}


def load_meta() -> Dict[str, Any]:
    return _read_json(META_PATH, {}) or {}


def snapshot_status() -> Dict[str, Any]:
    """离线体检本地快照：能不能直接用、还剩几天。

    不联网、不开浏览器 —— GUI 一启动就会调这个，不能用慢操作。
    """
    records = load_records()
    meta = load_meta()
    result: Dict[str, Any] = {
        "valid": False,
        "reason": "",
        "cookie_count": len(records),
        "saved_at": meta.get("saved_at", ""),
        "user_agent": meta.get("user_agent", ""),
        "uifid": meta.get("uifid", ""),
        "ttwid": meta.get("ttwid", ""),
        "nickname": meta.get("nickname", ""),
        "days_left": None,
        "expires_at": "",
        "snapshot_path": str(SNAPSHOT_PATH),
    }
    if not records:
        result["reason"] = "还没有登录过，请先扫码登录"
        return result

    mapping = {c["name"]: c for c in records if c.get("name")}
    if not any(mapping.get(n) for n in setting.AUTH_COOKIE_NAMES):
        result["reason"] = "快照里没有 sessionid，登录态不完整，请重新扫码"
        return result

    # 取所有登录态 Cookie 里最早到期的那个作为整体到期时间。
    now = time.time()
    deadlines = [
        float(mapping[n]["expires"])
        for n in setting.AUTH_COOKIE_NAMES
        if n in mapping and float(mapping[n].get("expires") or -1) > 0
    ]
    if not deadlines:
        # 全部是会话级 Cookie（浏览器关掉就没了）。这种情况能用，但期限未知，
        # 所以按兜底 TTL 给个保守提示。
        result.update(valid=True, reason="登录态可用（会话级 Cookie，期限未知）", days_left=None)
        return result

    expires_at = min(deadlines)
    days_left = (expires_at - now) / 86400
    result["days_left"] = round(days_left, 1)
    result["expires_at"] = _fmt(expires_at)

    if days_left <= 0:
        result["reason"] = f"登录态已于 {_fmt(expires_at)} 过期，请重新扫码"
        return result

    result.update(valid=True, reason=f"登录态可用，距过期还有 {days_left:.1f} 天")
    return result


def _save_snapshot(records: List[dict], meta: Dict[str, Any]) -> None:
    _write_json(SNAPSHOT_PATH, records)
    _write_json(META_PATH, meta)
    log.info(f"登录快照已保存：{SNAPSHOT_PATH}（{len(records)} 条 Cookie）")


# --------------------------------------------------------------------- 抓快照


def _read_uifid(page: Any, mapping: Dict[str, dict]) -> str:
    """取 uifid。签名要用它，而且**请求头里的 uifid 必须和签名里的一致**。

    优先级：Cookie ``UIFID`` > Cookie ``uifid`` > localStorage。
    """
    for name in ("UIFID", "uifid"):
        if name in mapping and mapping[name].get("value"):
            return mapping[name]["value"]
    try:
        value = page.evaluate(
            "() => window.localStorage.getItem('UIFID') "
            "|| window.localStorage.getItem('uifid') || ''"
        )
        return value or ""
    except Exception:  # noqa: BLE001 —— 取不到不算失败，签名时会用空值兜底
        return ""


def capture(session: BrowserSession, *, source: str = "scan") -> Dict[str, Any]:
    """把当前浏览器的 Cookie + 关键指纹抓成快照。"""
    records = session.cookie_records()
    mapping = {c["name"]: c for c in records if c.get("name")}

    try:
        ua = session.page.evaluate("() => navigator.userAgent")
    except Exception:  # noqa: BLE001
        ua = ""

    # 顺手把昵称也读出来，GUI 上显示"已登录：xxx"比显示一堆 Cookie 友好
    nickname = ""
    for selector in setting.LOGGED_IN_SELECTORS:
        try:
            node = session.page.locator(selector).first
            if node.count() == 0:
                continue
            alt = node.get_attribute("alt") or ""
            title = node.get_attribute("title") or ""
            nickname = (alt or title).strip()
            if nickname:
                break
        except Exception:  # noqa: BLE001
            continue

    now = datetime.now().astimezone()
    deadlines = [
        float(mapping[n]["expires"])
        for n in setting.AUTH_COOKIE_NAMES
        if n in mapping and float(mapping[n].get("expires") or -1) > 0
    ]

    meta = {
        "saved_at": now.isoformat(timespec="seconds"),
        "source": source,
        "browser_channel": session.channel,
        "user_agent": ua,
        "uifid": _read_uifid(session.page, mapping),
        "ttwid": (mapping.get("ttwid") or {}).get("value", ""),
        "nickname": nickname,
        "cookie_count": len(records),
        "has_ms_token": bool((mapping.get("msToken") or {}).get("value")),
        "auth_expires_at": _fmt(min(deadlines)) if deadlines else "",
        "auth_cookie_names": [n for n in setting.AUTH_COOKIE_NAMES if n in mapping],
    }
    _save_snapshot(records, meta)
    return meta


# --------------------------------------------------------------------- 页面交互


def _logged_in(session: BrowserSession) -> bool:
    """判据只认 Cookie。

    为什么不看 DOM：抖音登录面板登录成功后会停留一小会儿才关，这期间页面上的
    "登录"按钮还在；反过来，某些 A/B 版本的头像 */ 元素没有 ``data-e2e``。
    两边的误判方向都是坏的，只有 ``sessionid`` 的出现是确定的。
    """
    mapping = session.cookie_map()
    return any(mapping.get(n) for n in setting.AUTH_COOKIE_NAMES)


def _open_login_panel(session: BrowserSession) -> bool:
    """点开右上角的「登录」，把二维码露出来。

    点不到也不算失败：浏览器是可见的，用户自己点一下就行，所以这里只提示不抛错。
    """
    page = session.page
    for selector in setting.LOGIN_BUTTON_SELECTORS:
        try:
            node = page.locator(selector).first
            if node.count() == 0:
                continue
            node.click(timeout=3000)
            log.info(f"已点开登录面板（选择器 {selector}）")
            # 等二维码容器出来，出现了才说明真的打开了
            for panel in setting.LOGIN_PANEL_SELECTORS:
                try:
                    if page.locator(panel).first.count() > 0:
                        log.info("登录面板已加载，可以扫码了")
                        return True
                except Exception:  # noqa: BLE001
                    continue
            return True
        except Exception as exc:  # noqa: BLE001
            log.debug(f"用 {selector} 点登录失败：{exc}")
            continue

    log.warning("没能自动点开「登录」按钮，请在浏览器窗口右上角手动点一下「登录」")
    return False


# --------------------------------------------------------------------- 主流程


def scan_login(
    *,
    timeout: float = setting.LOGIN_TIMEOUT_S,
    headless: bool = False,
    on_event: OnEvent = None,
    profile: str = "default",
) -> Dict[str, Any]:
    """开浏览器等你扫码，成功后落盘并返回 meta。

    :param timeout: 等扫码的秒数。超时抛 :class:`LoginError`。
    :param headless: 扫码必须 False（无头看不到二维码）。保留这个参数是为了
        以后"已有 Profile 时只验证一下"的用法。
    """
    _emit(on_event, "正在启动浏览器…")
    session = launch(headless=headless, profile=profile)
    try:
        _emit(on_event, "打开抖音首页…")
        session.goto(setting.HOME_URL)
        time.sleep(setting.HOME_SETTLE_S)

        if _logged_in(session):
            _emit(on_event, "检测到浏览器里已有登录态，直接复用")
            return capture(session, source="profile")

        _open_login_panel(session)
        _emit(
            on_event,
            f"请用抖音 App 扫描浏览器里的二维码登录（最长等 {int(timeout)} 秒）",
        )

        deadline = time.time() + timeout
        announced = False
        while time.time() < deadline:
            time.sleep(setting.LOGIN_POLL_S)
            if _logged_in(session):
                # 等 passport 把 sid_guard / uid_tt / passport_csrf_token
                # 这一整套写完再抓，否则快照会缺字段。
                _emit(on_event, "扫码成功，正在保存登录态…")
                time.sleep(2.5)
                meta = capture(session, source="scan")
                _emit(on_event, f"登录成功：{meta.get('nickname') or '已获取登录态'}")
                return meta
            remaining = int(deadline - time.time())
            if not announced and remaining <= int(timeout) - 15:
                announced = True
                _emit(on_event, f"仍在等待扫码…（剩余 {remaining} 秒）")

        raise LoginError(
            f"等待扫码超时（{int(timeout)} 秒）。确认手机抖音已登录，"
            "并在浏览器窗口里重新点「登录」→ 扫码。",
            needs_human=True,
        )
    finally:
        session.close()


def ensure_login(
    *,
    force: bool = False,
    headless: bool = False,
    on_event: OnEvent = None,
) -> Dict[str, Any]:
    """"保证有可用登录态"：快照能用就直接返回，不能用就扫码。

    抓取流程入口一律调这个，不要直接调 :func:`scan_login` —— 否则每次跑任务都会
    弹一次浏览器，哪怕快照还有 50 天有效期。
    """
    if not force:
        status = snapshot_status()
        if status["valid"]:
            _emit(on_event, status["reason"])
            return load_meta()
        _emit(on_event, status["reason"])
    return scan_login(headless=headless, on_event=on_event)


def logout(*, drop_profile: bool = False) -> None:
    """删快照。``drop_profile=True`` 连浏览器 Profile 一起删（彻底重来用）。"""
    for path in (SNAPSHOT_PATH, META_PATH):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
    log.info("登录快照已删除")
    if drop_profile:
        import shutil

        target = SESSION_DIR / "chrome_data"
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
            log.info(f"浏览器 Profile 已删除：{target}")


def login_status() -> Dict[str, Any]:
    """给 GUI / 命令行用的登录体检结果。"""
    status = snapshot_status()
    status["snapshot_exists"] = SNAPSHOT_PATH.exists()
    status["profile_dir"] = str(SESSION_DIR / "chrome_data")
    return status


# --------------------------------------------------------------------- 命令行


def _main(argv: Optional[List[str]] = None) -> int:
    """``python -m core.login`` 的入口，方便不开 GUI 时快速登录/体检。

    * 不带参数：有可用快照就打印，没有就扫码登录；
    * ``--force``：强制重新扫码；
    * ``--status``：只体检，绝不联网；
    * ``--logout``：删快照。
    """
    import argparse

    parser = argparse.ArgumentParser(description="抖音扫码登录")
    parser.add_argument("--force", action="store_true", help="忽略快照，强制重新扫码")
    parser.add_argument("--status", action="store_true", help="只体检本地快照")
    parser.add_argument("--logout", action="store_true", help="删除登录快照")
    parser.add_argument("--headless", action="store_true", help="无头模式（扫码时无效）")
    args = parser.parse_args(argv)

    if args.logout:
        logout()
        return 0

    if args.status:
        print(json.dumps(login_status(), ensure_ascii=False, indent=2))
        return 0

    try:
        meta = ensure_login(force=args.force, headless=args.headless, on_event=print)
    except LoginError as exc:
        print(f"⛔ {exc.message}")
        return 1
    except RuntimeError as exc:
        print(f"⛔ {exc}")
        return 1

    print(f"✅ 登录态就绪：{meta.get('nickname') or '（未取到昵称）'}")
    print(f"   快照：{SNAPSHOT_PATH}")
    print(f"   uifid：{(meta.get('uifid') or '')[:24]}…")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
