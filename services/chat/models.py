"""问答用的数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class Provider:
    """一个模型供应商（任何 OpenAI 兼容端点都算）。"""

    id: str = ""
    name: str = ""
    protocol: str = "openai"
    base_url: str = ""
    #: 只在内存里出现；落库的是密文
    api_key: str = ""
    enabled: bool = True
    status: str = "untested"
    last_error: str = ""
    last_tested_at: str = ""
    last_synced_at: str = ""
    model_count: int = 0

    def masked_key(self) -> str:
        if not self.api_key:
            return ""
        if len(self.api_key) <= 8:
            return "********"
        return f"{self.api_key[:4]}****{self.api_key[-4:]}"


@dataclass
class ModelInfo:
    """供应商返回的一个模型。"""

    model_id: str = ""
    display_name: str = ""
    provider_id: str = ""
    provider_name: str = ""
    enabled: bool = True
    available: bool = True

    def label(self) -> str:
        return f"{self.display_name or self.model_id}"


@dataclass
class Citation:
    """回答里 ``[n]`` 对应的出处：哪条视频、哪一段、几点几秒。"""

    n: int = 0
    aweme_id: str = ""
    title: str = ""
    start: float = 0.0
    end: float = 0.0
    text: str = ""
    score: float = 0.0

    def stamp(self) -> str:
        return f"{int(self.start) // 60:02d}:{int(self.start) % 60:02d}"

    def line(self) -> str:
        title = (self.title or self.aweme_id)[:18]
        return f"[{self.n}] {self.stamp()} {title}"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "n": self.n, "aweme_id": self.aweme_id, "title": self.title,
            "start": round(self.start, 1), "end": round(self.end, 1),
            "text": self.text[:120], "score": round(self.score, 3),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Citation":
        return cls(
            n=int(data.get("n") or 0), aweme_id=str(data.get("aweme_id") or ""),
            title=str(data.get("title") or ""), start=float(data.get("start") or 0),
            end=float(data.get("end") or 0), text=str(data.get("text") or ""),
            score=float(data.get("score") or 0),
        )


@dataclass
class ChatMessage:
    role: str = "user"
    content: str = ""
    citations: List[Citation] = field(default_factory=list)
    llm_model: str = ""
    created_at: str = ""


@dataclass
class Conversation:
    id: int = 0
    title: str = ""
    scope: str = "set"
    context_key: str = ""
    provider_id: str = ""
    model_id: str = ""
    created_at: str = ""
    updated_at: str = ""


@dataclass
class ChatReply:
    content: str = ""
    citations: List[Citation] = field(default_factory=list)
    model: str = ""
    elapsed_s: float = 0.0
    error: str = ""
    stopped: bool = False
