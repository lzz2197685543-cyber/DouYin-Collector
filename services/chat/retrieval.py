"""检索：把"整段转写"切成窗口，按问题挑最相关的几段带进上下文。

为什么需要它：一次问答只能塞几万字符，一个博主 100 条视频的转写是几十万字。
不检索就只能截断，那等于只看前几条。

实现选择：**jieba 分词 + TF-IDF 余弦**，不用向量模型。理由：
* 段数规模是几千，TF-IDF 毫秒级，加载嵌入模型反而慢；
* 中文口播里"关键词命中"已经能解释 80% 的问题（工具名、数字、平台名）；
* 不过多一个依赖、不用 GPU、离线可用。

窗口策略：相邻小段合并成 ~25 秒 / ≤220 字的一段。太碎会把一句话切断，
太大又会把不相关内容带进来。
"""

from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Sequence

from services.chat.models import Citation
from services.transcribe.models import Segment, Transcript
from utils.logger import get_logger

log = get_logger("douyin_chat")

WINDOW_SECONDS = 25.0
WINDOW_CHARS = 220

#: 常见虚词/口水词，检索时没有区分度
STOPWORDS = set("""
的 了 是 在 我 你 他 她 它 我们 你们 他们 这 那 这个 那个 就 也 都 还 和 与 跟 把 被 给
对 从 到 然后 其实 就是 一个 什么 怎么 因为 所以 但是 如果 可以 可能 现在 时候 大家 自己
一下 这样 那样 比较 非常 真的 已经 需要 应该 知道 觉得 说 讲 看 做 用 有 没有 不是
""".split())

_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]+|[A-Za-z][A-Za-z0-9_\-\.]*|\d+(?:\.\d+)?")


def tokenize(text: str) -> List[str]:
    """中文走 jieba，英文/数字按原样；去掉停用词和单字。"""
    if not text:
        return []
    try:
        import jieba

        words = jieba.lcut_for_search(text)
    except Exception:  # noqa: BLE001 —— 没装 jieba 就退回正则粗切
        words = _TOKEN_RE.findall(text)
    tokens: List[str] = []
    for word in words:
        word = word.strip().lower()
        if not word or word in STOPWORDS:
            continue
        if len(word) == 1 and not word.isdigit():
            continue
        if word.isdigit() and len(word) < 3:
            continue
        tokens.append(word)
    return tokens


def build_windows(segments: Sequence[Segment]) -> List[Citation]:
    """把小段合并成窗口。``start``/``end`` 保留原始秒数，供引用跳转。"""
    windows: List[Citation] = []
    buffer: List[Segment] = []

    def flush() -> None:
        if not buffer:
            return
        text = "".join(seg.text for seg in buffer).strip()
        if text:
            windows.append(Citation(
                start=buffer[0].start, end=buffer[-1].end, text=text,
            ))
        buffer.clear()

    chars = 0.0
    for seg in segments:
        buffer.append(seg)
        chars += len(seg.text)
        span = buffer[-1].end - buffer[0].start
        if span >= WINDOW_SECONDS or chars >= WINDOW_CHARS:
            flush()
            chars = 0.0
    flush()
    return windows


class SegmentIndex:
    """一次会话范围内的检索索引。"""

    def __init__(self, transcripts: Iterable[Transcript]) -> None:
        self.documents: List[Citation] = []
        for transcript in transcripts:
            for window in build_windows(transcript.segments):
                window.aweme_id = transcript.aweme_id
                window.title = transcript.title
                self.documents.append(window)
        self._matrix = None
        self._vectorizer = None
        self._tokens: List[List[str]] = []

    # ------------------------------------------------------------------ 构建
    @property
    def size(self) -> int:
        return len(self.documents)

    def build(self) -> None:
        if not self.documents:
            return
        self._tokens = [tokenize(doc.text) for doc in self.documents]
        try:
            from sklearn.feature_extraction.text import TfidfVectorizer

            self._vectorizer = TfidfVectorizer(
                analyzer=lambda text: tokenize(text), sublinear_tf=True, min_df=1,
            )
            self._matrix = self._vectorizer.fit_transform([doc.text for doc in self.documents])
        except Exception as exc:  # noqa: BLE001 —— 没装 sklearn 就退回关键词打分
            log.warning("TF-IDF 不可用，退回关键词检索：%s", exc)
            self._vectorizer = None
            self._matrix = None

    # ------------------------------------------------------------------ 检索
    def search(self, query: str, k: int = 6) -> List[Citation]:
        if not self.documents:
            return []
        query_tokens = tokenize(query)
        if not query_tokens:
            return []

        results: List[Citation] = []
        if self._matrix is not None and self._vectorizer is not None:
            try:
                from sklearn.metrics.pairwise import cosine_similarity

                q_vec = self._vectorizer.transform([query])
                scores = cosine_similarity(q_vec, self._matrix)[0]
                order = scores.argsort()[::-1]
                for index in order:
                    if scores[index] <= 0.01:
                        break
                    doc = self.documents[int(index)]
                    results.append(self._copy(doc, float(scores[index])))
            except Exception as exc:  # noqa: BLE001
                log.warning("向量检索失败，退回关键词：%s", exc)
                results = []

        if not results:
            results = self._keyword_search(query_tokens)

        return self._renumber(results[:k])

    def _keyword_search(self, query_tokens: List[str]) -> List[Citation]:
        wanted = set(query_tokens)
        scored: List[Citation] = []
        for doc, tokens in zip(self.documents, self._tokens or [[] for _ in self.documents]):
            if not tokens:
                continue
            hit = len(wanted & set(tokens))
            if hit <= 0:
                continue
            score = hit / (len(tokens) ** 0.5)
            scored.append(self._copy(doc, score))
        scored.sort(key=lambda item: item.score, reverse=True)
        return scored

    def _copy(self, doc: Citation, score: float) -> Citation:
        return Citation(
            aweme_id=doc.aweme_id, title=doc.title, start=doc.start,
            end=doc.end, text=doc.text, score=score,
        )

    @staticmethod
    def _renumber(items: List[Citation]) -> List[Citation]:
        """把 ``[1] [2] …`` 编好号；模型引用的是这个编号。"""
        for index, item in enumerate(items, start=1):
            item.n = index
        return items


def video_context(transcript: Transcript, max_chars: int = 60000) -> List[Citation]:
    """单条视频：直接给全文窗口（不检索），只在超长时截断。"""
    windows = build_windows(transcript.segments)
    for window in windows:
        window.aweme_id = transcript.aweme_id
        window.title = transcript.title
    citations: List[Citation] = []
    total = 0
    for window in windows:
        if total + len(window.text) > max_chars:
            break
        citations.append(window)
        total += len(window.text)
    for index, item in enumerate(citations, start=1):
        item.n = index
    return citations
