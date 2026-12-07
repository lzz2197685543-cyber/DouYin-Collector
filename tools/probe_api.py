"""接口探针：分层判断"现在到底能不能拿到数据"，以及卡在哪一层。

抓不到数据时先跑它，比在 GUI 里瞎试快得多：

    python tools/probe_api.py                 # 用演示博主跑一次
    python tools/probe_api.py --sec-uid xxx
    python tools/probe_api.py --raw           # 打印响应前 800 字

它按顺序检查三层，任何一层不通都能立刻看出是谁的问题：

1. **登录态**  —— 本地快照有没有 sessionid、还剩几天；
2. **主通道**  —— 页面内 ``fetch``（项目实际用的方式）。通=一切正常；
3. **老通道**  —— 纯 HTTP + ``a_bogus``。故意保留这一层，用来确认"新签名门槛还在"：
   如果哪天它突然也通了，说明抖音把 secsdk 校验去掉了，可以考虑去掉浏览器依赖。

返回码：0 主通道正常；1 登录态问题；2 签名/风控问题；3 网络或其它。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils.console import setup_console  # noqa: E402

setup_console()

from config.setting import API_HOST, POST_API  # noqa: E402
from core.api import DouyinApi  # noqa: E402
from core.browser import launch  # noqa: E402
from core.login import cookie_dict, load_meta, snapshot_status  # noqa: E402

DEMO_SEC_UID = "MS4wLjABAAAABe0Sk4t-7qp3gxByNKJfKdsoTNQQRC5NQ-17V5MU8bU"

#: 老通道用的参数表。这些值全部参与签名，所以签名和实际请求必须用同一份。
LEGACY_QUERY = {
    "device_platform": "webapp",
    "aid": "6383",
    "channel": "channel_pc_web",
    "max_cursor": "0",
    "locate_query": "false",
    "show_live_replay_strategy": "1",
    "need_time_list": "1",
    "time_list_query": "0",
    "whale_cut_token": "",
    "cut_version": "1",
    "count": "18",
    "publish_video_strategy_type": "2",
    "from_user_page": "1",
    "update_version_code": "170400",
    "pc_client_type": "1",
    "pc_libra_divert": "Windows",
    "support_h265": "1",
    "support_dash": "1",
    "cpu_core_num": "6",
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
    "device_memory": "8",
    "platform": "PC",
    "downlink": "10",
    "effective_type": "4g",
    "round_trip_time": "100",
}


def check_login() -> bool:
    print("=" * 64)
    print("① 登录态")
    status = snapshot_status()
    print(f"   {status['reason']}（{status['cookie_count']} 条 Cookie）")
    if status["valid"]:
        print(f"   到期时间：{status.get('expires_at') or '会话级'}")
    return bool(status["valid"])


def check_page_fetch(sec_uid: str, raw: bool) -> tuple[bool, str]:
    """主通道：页面内 fetch。返回 (是否通过, 说明)。"""
    print("=" * 64)
    print("② 主通道：页面内 fetch（项目实际使用的方式）")
    session = None
    try:
        session = launch(headless=True)
        api = DouyinApi(session)
        api.open(sec_uid)
        data = api.post_list(sec_uid, cursor="0", count=18)
        items = data.get("aweme_list") or []
        print(f"   ✅ HTTP 200，拿到 {len(items)} 条，has_more={data.get('has_more')}")
        print(f"   耗时：{api.summary()}")
        if items:
            first = items[0]
            print(f"   首条：{(first.get('desc') or '')[:40]!r} "
                  f"aweme_id={first.get('aweme_id')} "
                  f"点赞={(first.get('statistics') or {}).get('digg_count')}")
        if raw:
            print(json.dumps(data, ensure_ascii=False)[:800])
        return bool(items), "ok"
    except Exception as exc:  # noqa: BLE001
        print(f"   ⛔ 失败：{type(exc).__name__}: {exc}")
        return False, str(exc)
    finally:
        if session is not None:
            session.close()


def check_legacy_http(sec_uid: str, raw: bool) -> int:
    """老通道：纯 HTTP + a_bogus。用来确认新签名门槛是否还在。"""
    print("=" * 64)
    print("③ 老通道：纯 HTTP + a_bogus（诊断用，预期被拒）")
    import requests

    from core.signer import SignerError, sign

    meta = load_meta()
    ua = meta.get("user_agent", "")
    uifid = meta.get("uifid", "")
    cookies = cookie_dict()

    query = dict(LEGACY_QUERY, sec_user_id=sec_uid)
    url = f"{API_HOST}{POST_API}?{urlencode(query)}"
    try:
        a_bogus = sign(url, uifid)
        print(f"   a_bogus 仍能生成：{len(a_bogus)} 字符")
    except SignerError as exc:
        print(f"   ⛔ 签名器不可用：{exc}")
        return 3

    headers = {
        "accept": "application/json, text/plain, */*",
        "accept-language": "zh-CN,zh;q=0.9",
        "referer": f"https://www.douyin.com/user/{sec_uid}",
        "user-agent": ua or "Mozilla/5.0",
    }
    if uifid:
        headers["uifid"] = uifid

    try:
        resp = requests.get(f"{url}&a_bogus={a_bogus}", headers=headers,
                            cookies=cookies, timeout=20)
    except requests.RequestException as exc:
        print(f"   ⛔ 网络错误：{exc}")
        return 3

    text = resp.text
    print(f"   HTTP {resp.status_code} | {len(text)} 字节")
    if resp.status_code == 200:
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            print("   响应不是 JSON")
            return 3
        if data.get("aweme_list"):
            print("   ⚠️ 老通道居然通了 —— 说明 secsdk 门槛被去掉，可以简化架构了")
            return 0
        print(f"   登录态/权限问题：status_code={data.get('status_code')}")
        return 1

    print(f"   被拒：{text[:200]}")
    print("   这是**预期结果**：新门槛 x-secsdk-web-signature 仍然生效")
    return 2


def main() -> int:
    parser = argparse.ArgumentParser(description="抖音接口分层探针")
    parser.add_argument("--sec-uid", default=DEMO_SEC_UID, help="博主 sec_user_id")
    parser.add_argument("--raw", action="store_true", help="打印响应片段")
    parser.add_argument("--skip-legacy", action="store_true", help="跳过老通道测试")
    args = parser.parse_args()

    if not check_login():
        print("=" * 64)
        print("⛔ 先解决登录态：python -m core.login --force")
        return 1

    ok, _detail = check_page_fetch(args.sec_uid, args.raw)

    legacy_code = 0
    if not args.skip_legacy:
        legacy_code = check_legacy_http(args.sec_uid, args.raw)

    print("=" * 64)
    if ok:
        print("结论：主通道正常，可以抓取。")
        if legacy_code == 2:
            print("      （老通道如预期被拒，说明依赖浏览器的方案是对的）")
        return 0
    print("结论：主通道也不通。依次检查：登录态是否过期 → 抖音是否改版 → 网络。")
    print("      改版的话见 分析报告.md 第 7 节「失效应急手册」。")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
