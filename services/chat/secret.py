"""把 API Key 加密后再落库。

为什么不是明文：``data/`` 是用户会随手翻、随手备份、随手发群里的目录。
明文 key 等于把账号送人。

做法和 FusionCanvas 一致（Fernet 对称加密），密钥文件放在 ``data/.chat_key``：
**这台机器上的这个用户能解密**，换个用户/换台机器解不开（key 文件不在）。
这不是保险箱，但对"防手滑、防截图、防误传"足够；真要防本机提权，得用 DPAPI，
那是另一档工程复杂度，不值当。
"""

from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path
from typing import Optional

from utils.logger import get_logger
from utils.paths import DATA_DIR, ensure_dir

log = get_logger("douyin_chat")

KEY_FILE = DATA_DIR / ".chat_key"


def _export_key(secret: str) -> bytes:
    """把任意长度的 secret 压成 Fernet 要的 32 字节 url-safe base64。"""
    return base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())


def _load_secret() -> str:
    if KEY_FILE.exists():
        try:
            text = KEY_FILE.read_text(encoding="utf-8").strip()
            if text:
                return text
        except OSError as exc:  # noqa: BLE001
            log.warning("密钥文件读不了，重新生成：%s", exc)
    ensure_dir(DATA_DIR)
    secret = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    try:
        KEY_FILE.write_text(secret, encoding="utf-8")
    except OSError as exc:  # noqa: BLE001
        log.warning("密钥文件写不了（本次用临时 key）：%s", exc)
    return secret


def _cipher():
    from cryptography.fernet import Fernet

    return Fernet(_export_key(_load_secret()))


def encrypt(api_key: str) -> str:
    if not api_key:
        return ""
    try:
        return _cipher().encrypt(api_key.encode("utf-8")).decode("ascii")
    except Exception as exc:  # noqa: BLE001
        log.warning("加密失败（降级为不落库）：%s", exc)
        return ""


def decrypt(token: Optional[str]) -> str:
    if not token:
        return ""
    try:
        return _cipher().decrypt(token.encode("ascii")).decode("utf-8")
    except Exception:  # noqa: BLE001 —— 换了机器/密钥文件丢了，解不开就空
        return ""


def mask(api_key: str) -> str:
    if not api_key:
        return ""
    if len(api_key) <= 8:
        return "********"
    return f"{api_key[:4]}****{api_key[-4:]}"


def key_file() -> Path:
    return KEY_FILE
