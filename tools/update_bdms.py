"""从抠包重建可交付的 BDMS 签名件。

为什么要"重建"而不是直接用 ``抖音.js``：

1. **uifid 被写死在 JS 里**。原包的 ``get_ab`` 在 ``bdmsInvokeList`` 里塞了一个固化的
   uifid 字符串（抓包时那个设备的值）。签名覆盖了这个 header，所以请求头里的
   ``uifid`` 必须和签名里的一致 —— 换账号后如果还用旧值，签名和请求就对不上。
2. **调试日志是性能毒瘤**。``get_enviroment`` 给 window/document 全套 Proxy，
   每次属性读写都 ``console.log`` 拼字符串。实测一次 ``get_ab`` 会打出几十万行；
   PyExecJS 还要把这些 stdout 全量读走。
3. 需要一个 ``module.exports``，才能被 Node 侧常驻进程 require。

改造只做这三件事，**不动 BDMS 主体逻辑**：把 UA 换成当前会话的 UA、把 uifid 变成
参数、注入静默版 ``get_enviroment`` + 参数化 ``get_ab``。这样以后抖音发版，只要重新
下载原始 JS 再跑一遍本脚本即可。

    python tools/update_bdms.py                 # 用登录快照里的 UA
    python tools/update_bdms.py --ua "Mozilla/5.0 ..."   # 手动指定
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from utils.console import setup_console  # noqa: E402

setup_console()

from utils.paths import CACHE_DIR, ROOT, ensure_dir  # noqa: E402

#: 原始抠包（抓包时保存的那份，永不修改）
SOURCE_JS = CACHE_DIR / "source" / "bdms_1.0.1.19.js"

#: 交付目录
OUT_DIR = ROOT / "utils" / "bdms"
OUT_JS = OUT_DIR / "bdms.js"
OUT_MANIFEST = OUT_DIR / "VERSION.json"

#: ``xmlhttprequest`` 是 BDMS 在 Node 下唯一的硬依赖（原包用的就是它）。
NODE_MODULES_SRC = CACHE_DIR / "recon" / "p0" / "node_modules"

#: 注入到原文件末尾的补丁。
#:
#: * ``get_enviroment`` —— 覆盖上面那个带 console.log 的调试版。同一作用域内后声明的
#:   函数生效，所以 ``get_ab`` 跑起来用的是这个。**保留 eval 的语义**：原版是靠
#:   ``eval('window = new Proxy(window, ...)')`` 去改**全局变量**的，改成给数组元素
#:   赋值会静默失效（改的是数组，不是 window）。
#: * ``get_ab(url, uifid)`` —— 参数化 uifid，去掉三个 console.log 回调。
PATCH = r"""

// ==================== 交付补丁（tools/update_bdms.py 注入） ====================
// 上面那份是抓包时的调试版；下面两个声明会覆盖它，行为保持一致但没有日志噪音。

function get_enviroment(proxy_array) {
    var handler = '{"get":function(target,property,receiver){return target[property];},' +
                  '"set":function(target,property,value,receiver){return Reflect.set(...arguments);}}';
    for (var i = 0; i < proxy_array.length; i++) {
        eval('try{\n' + proxy_array[i] + ';\n'
            + proxy_array[i] + '=new Proxy(' + proxy_array[i] + ', ' + handler + ')}catch (e) {\n'
            + proxy_array[i] + '={};\n'
            + proxy_array[i] + '=new Proxy(' + proxy_array[i] + ', ' + handler + ')}');
    }
}

//: 生成 a_bogus。
//: @param url    完整请求 url（**不含** a_bogus 参数）
//: @param uifid  当前会话的 uifid；会作为请求头参与签名，因此真实请求也必须带同一个值
function get_ab(url, uifid) {
    var xhr_object = new XMLHttpRequest();
    xhr_object.bdmsInvokeList = [
        {args: ['GET', url, true], func: function () {}},
        {args: ['Accept', 'application/json, text/plain, */*'], func: function () {}},
        {args: ['uifid', uifid || ''], func: function () {}}
    ];
    get_enviroment(['xhr_object']);
    return window._bc.apply(xhr_object, [null]);
}

module.exports = {get_ab: get_ab, get_enviroment: get_enviroment};
// ==================== 补丁结束 =================================================
"""

_UA_RE = re.compile(r"('userAgent'\s*:\s*')(Mozilla/5\.0 [^']*)(')")


def detect_ua(source: str) -> str:
    """取原包里写死的 UA，用来判断"原始版本签的是哪个 UA"。"""
    match = _UA_RE.search(source)
    return match.group(2) if match else ""


def rewrite_ua(source: str, ua: str) -> tuple[str, int]:
    """把原包里的 UA 常量换成当前会话的 UA。返回 (新源码, 替换次数)。"""
    if not ua:
        return source, 0
    return _UA_RE.subn(lambda m: m.group(1) + ua + m.group(3), source)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description="重建 BDMS 签名件")
    parser.add_argument("--ua", default="", help="手动指定 UA；不给就用登录快照里的")
    parser.add_argument("--source", default=str(SOURCE_JS), help="原始 JS 路径")
    args = parser.parse_args()

    source_path = Path(args.source)
    if not source_path.exists():
        print(f"⛔ 找不到原始 JS：{source_path}")
        return 2

    source = source_path.read_text(encoding="utf-8")
    original_ua = detect_ua(source)

    ua = args.ua
    if not ua:
        from core.login import load_meta

        ua = load_meta().get("user_agent", "")
    if not ua:
        ua = original_ua
        print("⚠️ 没拿到登录快照里的 UA，沿用原包 UA")

    patched, count = rewrite_ua(source, ua)
    final = patched + PATCH

    ensure_dir(OUT_DIR)
    OUT_JS.write_text(final, encoding="utf-8")

    # 把 node 依赖一起带上：交付目录必须能独立 require
    vendor = OUT_DIR / "node_modules"
    if NODE_MODULES_SRC.exists() and not (vendor / "xmlhttprequest").exists():
        shutil.copytree(NODE_MODULES_SRC, vendor, dirs_exist_ok=True)
        print(f"已复制 node 依赖 → {vendor}")

    manifest = {
        "built_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_js": str(source_path),
        "source_sha256": sha256(source_path),
        "output_sha256": sha256(OUT_JS),
        "source_ua": original_ua,
        "build_ua": ua,
        "ua_replacements": count,
        "bdms_release": "b-1.0.1.19-fix.01",
        "bdms_sdk_version": "1.6.1",
    }
    OUT_MANIFEST.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(f"✅ 已生成 {OUT_JS}")
    print(f"   原始 UA：{original_ua}")
    print(f"   构建 UA：{ua}（替换 {count} 处）")
    print(f"   sha256：{manifest['output_sha256'][:16]}…")
    print(f"   BDMS ：{manifest['bdms_release']} / sdk {manifest['bdms_sdk_version']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
