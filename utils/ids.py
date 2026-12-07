"""从抖音的用户对象里取"抖音号"。

看着简单，其实有坑：接口里有两个字段都可能装着用户看到的那串号：

* ``unique_id`` —— 用户自己设置的抖音号（想改成什么改什么）；
* ``short_id``  —— 系统分配的号，**没设置过抖音号的账号只有这个**。

实测「宁夏博物馆」的 ``unique_id`` 是空字符串、``short_id`` 是 ``365814939``，
而用户在 App 里看到的抖音号就是 ``365814939``。只读 ``unique_id`` 会让
导出表里一整列空白 —— 这是用户最先注意到的字段，不能漏。

另外 ``short_id`` 偶尔是字面量 ``"0"``，那是"没有"的意思，要当空处理。
"""

from __future__ import annotations

from typing import Any, Dict


def pick_unique_id(user: Dict[str, Any]) -> str:
    """``unique_id`` 优先，空了退 ``short_id``；两个都没有返回空串。"""
    if not isinstance(user, dict):
        return ""
    for key in ("unique_id", "short_id"):
        value = user.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text and text not in ("0", "None"):
            return text
    return ""
