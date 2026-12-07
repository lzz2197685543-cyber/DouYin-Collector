"""原文 → 结构化要点。

要点不是"再写一段总结"，而是**能进表格、能筛选、能对比**的结构：

    {"一句话总结", "主题", "要点"[], "涉及数据"[], "提到的工具"[], "可执行建议"[], "金句"[]}

两个现实问题：

* 模型经常把 JSON 包在 ```json 围栏里，或者前后加一句"好的，以下是…" ——
  这里做容错解析，剥围栏、截取第一个 ``{`` 到最后一个 ``}``。
* 解析失败**不重试到天荒地老**：重试一次（附上"上次不是合法 JSON"），
  还失败就把要点留空，原文照样保存 —— 不能因为要点挂了把转写结果也丢掉。
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional

from services.transcribe.models import Transcript
from utils.logger import get_logger

log = get_logger("douyin_transcribe")

#: 转写全文超过这个长度就先截断（要点用不到那么多铺垫）
MAX_PROMPT_CHARS = 12000

#: 结果字段 → 期望类型，用来把模型偶尔返回的字符串列表纠正回来
LIST_FIELDS = ("要点", "涉及数据", "提到的工具", "可执行建议", "金句")
TEXT_FIELDS = ("一句话总结", "主题")

SYSTEM_PROMPT = (
    "你是中文视频内容分析助手，服务对象是电商卖家。"
    "你只输出 JSON，不要解释、不要 Markdown、不要代码围栏。"
)

class SummaryError(Exception):
    """要点生成失败（可读原因）。"""


def parse_summary(text: str) -> Optional[Dict[str, Any]]:
    """从模型输出里抠出合法的要点 JSON；失败返回 None。"""
    if not text:
        return None
    raw = text.strip()
    # 剥 ```json ... ``` 围栏
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1] if "\n" in raw else raw
        if raw.endswith("```"):
            raw = raw[:-3]
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(raw[start:end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None

    cleaned: Dict[str, Any] = {}
    for field in TEXT_FIELDS:
        value = data.get(field)
        if isinstance(value, str) and value.strip():
            cleaned[field] = value.strip()
    for field in LIST_FIELDS:
        value = data.get(field)
        if isinstance(value, str):
            value = [item.strip() for item in value.replace("；", "\n").split("\n") if item.strip()]
        if isinstance(value, list):
            items = [str(item).strip() for item in value if str(item).strip()]
            if items:
                cleaned[field] = items
    # 一个字段都没解析出来，视同失败
    return cleaned or None


def _render_user_prompt(template: str, transcript: Transcript, text: str) -> str:
    """把 {title}/{author}/{duration}/{text} 填进去。

    不用 str.format：用户模板里可能直接写 JSON 的 `{` `}`，format 会当成占位符报错。
    """
    values = {
        "title": transcript.title or "（无标题）",
        "author": transcript.author or "（未知作者）",
        "text": text,
    }
    rendered = template
    for key, value in values.items():
        rendered = rendered.replace("{" + key + "}", value)
    duration = f"{transcript.duration_s:.0f}"
    rendered = rendered.replace("{duration:.0f}", duration).replace("{duration}", duration)
    rendered = rendered.replace("{{", "{").replace("}}", "}")
    if "{text}" not in template:
        rendered += "\n\n转写全文：\n" + text
    return rendered


class SummaryService:
    """把一次 LLM 调用包装成"给转写生成要点"。"""

    def __init__(
        self,
        complete: Callable[[List[Dict[str, str]], float], str],
        *,
        model: str = "",
        max_chars: int = MAX_PROMPT_CHARS,
    ) -> None:
        #: ``complete(messages, temperature) -> str``，由 chat.llm 提供
        self.complete = complete
        self.model = model
        self.max_chars = max_chars

    def build_messages(self, transcript: Transcript) -> List[Dict[str, str]]:
        text = transcript.text
        if len(text) > self.max_chars:
            text = text[: self.max_chars] + "……（后文省略）"
        from services.chat import prompts

        user = _render_user_prompt(prompts.summary_user_template(), transcript, text)
        return [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ]

    def summarize(self, transcript: Transcript) -> Optional[Dict[str, Any]]:
        if not transcript.text:
            return None
        messages = self.build_messages(transcript)
        try:
            answer = self.complete(messages, 0.2)
        except Exception as exc:  # noqa: BLE001 —— 网络/额度问题都归到这里
            raise SummaryError(f"{type(exc).__name__}: {exc}") from exc

        parsed = parse_summary(answer)
        if parsed is not None:
            return parsed

        log.warning("要点不是合法 JSON，带提示重试一次…")
        retry = messages + [
            {"role": "assistant", "content": answer[:2000]},
            {"role": "user", "content": "上面不是合法 JSON。只输出 JSON 对象，不要任何其他文字。"},
        ]
        try:
            answer = self.complete(retry, 0.0)
        except Exception as exc:  # noqa: BLE001
            raise SummaryError(f"{type(exc).__name__}: {exc}") from exc
        parsed = parse_summary(answer)
        if parsed is None:
            log.warning("要点解析仍失败，保留原文、要点留空：%s", (answer or "")[:120])
        return parsed
