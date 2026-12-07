"""转写相关的小数据模型。

只有一个原则：**落盘的东西要能自己解释自己**。缓存 JSON 里除了文本，还记着
"用哪个模型、什么音源、转写耗时多少"，换模型/换音源时才能判断要不要重跑。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class Segment:
    """一段话：起止秒数 + 文本。时间戳是"引用跳转"的锚点，丢了就不能定位。"""

    start: float = 0.0
    end: float = 0.0
    text: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {"start": round(self.start, 2), "end": round(self.end, 2), "text": self.text}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Segment":
        return cls(
            start=float(data.get("start") or 0.0),
            end=float(data.get("end") or 0.0),
            text=str(data.get("text") or ""),
        )


@dataclass
class Transcript:
    """一条作品的转写结果（= ``data/transcripts/<aweme_id>.json`` 的内存形态）。"""

    aweme_id: str = ""
    title: str = ""
    author: str = ""
    duration_s: float = 0.0
    audio: Dict[str, Any] = field(default_factory=dict)
    engine: Dict[str, Any] = field(default_factory=dict)
    text: str = ""
    segments: List[Segment] = field(default_factory=list)
    summary: Optional[Dict[str, Any]] = None
    stats: Dict[str, Any] = field(default_factory=dict)
    #: 质量提示，比如「疑似配乐/无口播」。只提示，不删数据。
    warnings: List[str] = field(default_factory=list)

    # ------------------------------------------------------------------ 派生
    @property
    def chars(self) -> int:
        return len(self.text)

    @property
    def model_name(self) -> str:
        return str(self.engine.get("model") or "")

    @property
    def speech_rate(self) -> float:
        """字/秒。口播一般 3~6；<1 基本可以怀疑没有真人说话。"""
        return self.chars / self.duration_s if self.duration_s > 0 else 0.0

    @property
    def has_summary(self) -> bool:
        return bool(self.summary)

    def summary_brief(self) -> str:
        """表格里显示的一行要点。"""
        if not self.summary:
            return ""
        return str(self.summary.get("一句话总结") or "")

    def points_text(self) -> str:
        """导出用的要点串：``要点`` 用 `` / `` 连起来。"""
        if not self.summary:
            return ""
        points = self.summary.get("要点") or []
        if isinstance(points, list):
            return " / ".join(str(p) for p in points)
        return str(points)

    def status_label(self) -> str:
        """界面"转写状态"列的文案。"""
        if self.warnings:
            return "⚠️ " + self.warnings[0]
        return f"✅ {self.chars:,} 字"

    # ------------------------------------------------------------------ 序列化
    def to_dict(self) -> Dict[str, Any]:
        return {
            "aweme_id": self.aweme_id,
            "title": self.title,
            "author": self.author,
            "duration_s": round(self.duration_s, 2),
            "audio": self.audio,
            "engine": self.engine,
            "text": self.text,
            "segments": [seg.to_dict() for seg in self.segments],
            "summary": self.summary,
            "stats": self.stats,
            "warnings": self.warnings,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Transcript":
        segments = [Segment.from_dict(item) for item in (data.get("segments") or [])]
        return cls(
            aweme_id=str(data.get("aweme_id") or ""),
            title=str(data.get("title") or ""),
            author=str(data.get("author") or ""),
            duration_s=float(data.get("duration_s") or 0.0),
            audio=dict(data.get("audio") or {}),
            engine=dict(data.get("engine") or {}),
            text=str(data.get("text") or ""),
            segments=segments,
            summary=data.get("summary") or None,
            stats=dict(data.get("stats") or {}),
            warnings=list(data.get("warnings") or []),
        )


@dataclass
class EngineResult:
    """引擎输出：文本、分段、语言、音频时长。"""

    text: str = ""
    segments: List[Segment] = field(default_factory=list)
    language: str = ""
    duration_s: float = 0.0
    elapsed_s: float = 0.0


@dataclass
class TranscribeItem:
    """单条转写的结果，供界面逐行回填。"""

    aweme_id: str
    ok: bool = False
    cached: bool = False
    chars: int = 0
    title: str = ""
    warning: str = ""
    error: str = ""
    seconds: float = 0.0


@dataclass
class TranscribeReport:
    items: List[TranscribeItem] = field(default_factory=list)
    elapsed_s: float = 0.0
    error: str = ""
    aborted: bool = False

    @property
    def ok(self) -> int:
        return sum(1 for item in self.items if item.ok)

    @property
    def cached(self) -> int:
        return sum(1 for item in self.items if item.cached)

    @property
    def failed(self) -> List[TranscribeItem]:
        return [item for item in self.items if not item.ok]
