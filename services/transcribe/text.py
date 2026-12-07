"""文本后处理。

Whisper 有个固定毛病：**中文音频经常转成繁体**（训练数据里繁简混杂）。
逐条给用户看"結算兩千元"很别扭，所以统一转简体再落盘。

用 ``opencc-python-reimplemented``（纯 Python，无编译依赖）。没装就原样返回 ——
繁体能读，缺依赖不该让转写直接失败。
"""

from __future__ import annotations

import re
from typing import Optional

from utils.logger import get_logger

log = get_logger("douyin_transcribe")

_converter = None
_converter_ready = False

#: 中文之间多出来的空格（Whisper 分段常带），统一去掉
_CJK_GAP = re.compile(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])")

#: 异体标点 → 正常中文标点（Whisper 会混用 U+FE10~FE19 那一组）
_PUNCT_MAP = str.maketrans({
    "﹐": "，", "﹑": "、", "﹒": "。", "﹗": "！", "﹖": "？",
    "﹕": "：", "﹔": "；", "﹐": "，", "‧": "·",
    "　": " ", "\u200b": "", "\ufeff": "",
})

#: 标点前面的空格（包括半角空格）
_SPACE_BEFORE_PUNCT = re.compile(r"\s+([，。！？、；：）】》」』])")
#: 标点后面紧跟中文时的空格
_SPACE_AFTER_PUNCT = re.compile(r"([，。！？、；：）】》」』])\s+(?=[\u4e00-\u9fff])")

#: 中文之间的半角标点 → 全角（Whisper 有时用 "," "?" 断句）
_HALF_TO_FULL = {",": "，", ".": "。", "?": "？", "!": "！", ":": "：", ";": "；"}
_HALF_PUNCT_CN = re.compile(r"(?<=[\u4e00-\u9fff])([,.:;!?])(?=[\u4e00-\u9fff])")


def _get_converter():
    global _converter, _converter_ready
    if _converter_ready:
        return _converter
    _converter_ready = True
    try:
        from opencc import OpenCC

        _converter = OpenCC("t2s")
    except Exception as exc:  # noqa: BLE001
        log.warning("opencc 不可用，保留原字（繁体不转换）：%s", exc)
        _converter = None
    return _converter


def to_simplified(text: str) -> str:
    if not text:
        return ""
    converter = _get_converter()
    if converter is None:
        return text
    try:
        return converter.convert(text)
    except Exception:  # noqa: BLE001 —— 个别生僻字会让 opencc 抛，整段退回去
        return text


def clean(text: str) -> str:
    """去中文间空格 + 归一并体标点 + 转简体 + 收尾空白。"""
    if not text:
        return ""
    normalized = text.translate(_PUNCT_MAP)
    normalized = _CJK_GAP.sub("", normalized)
    normalized = _SPACE_BEFORE_PUNCT.sub(r"\1", normalized)
    normalized = _SPACE_AFTER_PUNCT.sub(r"\1", normalized)
    normalized = _HALF_PUNCT_CN.sub(lambda m: _HALF_TO_FULL[m.group(1)], normalized)
    return to_simplified(normalized).strip()


def initial_prompt(language: Optional[str] = "zh") -> str:
    """给模型的提示词：引导简体 + 标点，减少"结巴式无标点"。"""
    if (language or "").lower().startswith("zh"):
        return "以下是普通话口播内容，请用简体中文转写，并加上标点。"
    return ""
