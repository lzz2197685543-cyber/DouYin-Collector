"""问答编排：选上下文 → 组 prompt → 流式回答 → 落库。

这里不做"多轮记忆压缩"之类的花活：历史只带最近几轮、且每条截断，
真正决定回答质量的是**检索进来的那几段转写**。
"""

from __future__ import annotations

import os
import time
from typing import Callable, Dict, Iterable, List, Optional

from services.chat import prompts
from services.chat.llm import LLMError, client_for
from services.chat.models import ChatMessage, ChatReply, Citation, ModelInfo, Provider
from services.chat.retrieval import SegmentIndex, video_context
from services.chat.store import ChatStore
from services.transcribe.models import Transcript
from services.transcribe.store import TranscriptStore
from services.transcribe.summary import SummaryService
from utils.logger import get_logger

log = get_logger("douyin_chat")

MAX_HISTORY_TURNS = 6
MAX_MATERIAL_CHARS = 12000

class ChatError(Exception):
    pass


class ChatService:
    def __init__(
        self,
        *,
        store: Optional[ChatStore] = None,
        transcript_store: Optional[TranscriptStore] = None,
    ) -> None:
        self.store = store or ChatStore()
        self.transcripts = transcript_store or TranscriptStore()

    # ------------------------------------------------------------------ 供应商
    def providers(self) -> List[Provider]:
        self.seed_from_env()
        return self.store.list_providers()

    def seed_from_env(self) -> None:
        """没有供应商时，用 ``DOUYIN_LLM_*`` 环境变量种一条。

        只在"一条都没有"时生效：用户自己配过就以界面为准，
        不能让环境变量悄悄覆盖用户的选择。
        """
        if self.store.list_providers():
            return
        api_key = os.environ.get("DOUYIN_LLM_API_KEY", "").strip()
        base_url = os.environ.get("DOUYIN_LLM_BASE_URL", "").strip()
        if not api_key or not base_url:
            return
        try:
            provider = self.store.save_provider(Provider(
                name="环境变量", base_url=base_url, api_key=api_key,
            ))
            model = os.environ.get("DOUYIN_LLM_MODEL", "").strip()
            if model:
                self.store.upsert_models(provider.id, [{"model_id": model}])
            log.info("已用环境变量初始化供应商（%s）", base_url)
        except Exception as exc:  # noqa: BLE001
            log.warning("环境变量供应商初始化失败：%s", exc)

    def models(self, provider_id: str = "", query: str = "") -> List[ModelInfo]:
        return [m for m in self.store.list_models(provider_id, query) if m.available and m.enabled]

    def save_provider(self, provider: Provider) -> Provider:
        if not provider.name.strip():
            raise ChatError("供应商名称不能为空")
        if not provider.base_url.strip().startswith("http"):
            raise ChatError("Base URL 要以 http:// 或 https:// 开头")
        return self.store.save_provider(provider)

    def delete_provider(self, provider_id: str) -> None:
        self.store.delete_provider(provider_id)

    def _remember_base(self, provider, client) -> None:
        """客户端自动补/去了 /v1 并成功：把校正后的地址写回供应商，下次直接命中。"""
        active = (getattr(client, "active_base", "") or "").rstrip("/")
        current = (provider.base_url or "").rstrip("/")
        if not active or active == current:
            return
        provider.base_url = active
        try:
            self.store.save_provider(provider)
            log.info("Base URL 已校正并保存：%s → %s", current, active)
        except Exception:  # noqa: BLE001 —— 存不下也不影响这次对话
            log.exception("Base URL 校正后保存失败")

    def test_provider(self, provider_id: str) -> str:
        """拉一次模型列表就算连通性测试：能列出来基本就能聊。"""
        provider = self.store.get_provider(provider_id)
        if provider is None:
            raise ChatError("供应商不存在")
        client = client_for(provider)
        try:
            models = client.list_models()
        except LLMError as exc:
            self.store.touch_provider(provider_id, status="error", error=str(exc), tested=True)
            raise ChatError(str(exc)) from exc
        self._remember_base(provider, client)
        count = self.store.upsert_models(provider_id, models)
        self.store.touch_provider(provider_id, status="ok", error="", tested=True, synced=True)
        return f"连接正常，拉到 {count} 个模型"

    def sync_models(self, provider_id: str) -> int:
        provider = self.store.get_provider(provider_id)
        if provider is None:
            raise ChatError("供应商不存在")
        client = client_for(provider)
        try:
            models = client.list_models()
        except LLMError as exc:
            self.store.touch_provider(provider_id, status="error", error=str(exc), tested=True)
            raise ChatError(str(exc)) from exc
        self._remember_base(provider, client)
        if not models:
            raise ChatError("这个端点没返回任何模型（有些供应商要手动填模型名）")
        count = self.store.upsert_models(provider_id, models)
        self.store.touch_provider(provider_id, status="ok", error="", synced=True)
        return count

    def summarizer(self, provider_id: str, model: str) -> Optional[SummaryService]:
        """给转写用的要点服务（同一条供应商/模型）。"""
        self.seed_from_env()
        provider = self.store.get_provider(provider_id) if provider_id else None
        if provider is None or not model:
            return None
        client = client_for(provider, model)

        def complete(messages, temperature=0.2) -> str:
            return client.complete(messages, temperature=temperature)

        return SummaryService(complete, model=model)

    # ------------------------------------------------------------------ 问答
    def answer(
        self,
        *,
        question: str,
        scope: str,
        context_key: str,
        provider_id: str,
        model: str,
        history: Optional[List[ChatMessage]] = None,
        transcripts: Optional[Iterable[Transcript]] = None,
        on_delta: Optional[Callable[[str], None]] = None,
        should_stop: Optional[Callable[[], bool]] = None,
        top_k: int = 6,
    ) -> ChatReply:
        question = (question or "").strip()
        if not question:
            raise ChatError("问题不能为空")
        self.seed_from_env()
        provider = self.store.get_provider(provider_id)
        if provider is None:
            raise ChatError("先选一个供应商（右上角「供应商」里建一个）")
        if not model:
            raise ChatError("先选一个模型")

        free = (scope or "").strip().lower() in ("free", "chat")
        items = list(transcripts or [])
        if free:
            # 自由聊天不需要材料，也不产生引用
            citations = []
            messages = self._build_free_messages(question, history or [])
        else:
            if not items:
                raise ChatError("这个范围里还没有转写内容：先在作品表勾选几条做「转写」")
            citations = self._collect_citations(scope, question, items, top_k=top_k)
            if not citations:
                raise ChatError("没检索到相关内容，换个问法或换个视频试试")
            messages = self._build_messages(question, citations, history or [], provider)
        client = client_for(provider, model)
        started = time.time()
        chunks: List[str] = []
        try:
            for piece in client.chat_stream(messages, should_stop=should_stop):
                chunks.append(piece)
                if on_delta:
                    try:
                        on_delta(piece)
                    except Exception:  # noqa: BLE001
                        pass
        except LLMError as exc:
            raise ChatError(str(exc)) from exc
        finally:
            self._remember_base(provider, client)

        content = "".join(chunks).strip()
        stopped = bool(should_stop and should_stop())
        return ChatReply(
            content=content, citations=citations, model=model,
            elapsed_s=round(time.time() - started, 1), stopped=stopped,
        )

    # ------------------------------------------------------------------ 内部
    def _collect_citations(
        self, scope: str, question: str, items: List[Transcript], *, top_k: int
    ) -> List[Citation]:
        if scope == "video" or len(items) == 1:
            return video_context(items[0])
        index = SegmentIndex(items)
        index.build()
        return index.search(question, k=top_k)

    @staticmethod
    def _build_free_messages(question: str, history: List[ChatMessage]) -> List[Dict[str, str]]:
        messages: List[Dict[str, str]] = [
            {"role": "system", "content": prompts.free_system()}
        ]
        recent = [m for m in history if m.role in ("user", "assistant")][-MAX_HISTORY_TURNS * 2:]
        for message in recent:
            content = message.content.strip()
            if content:
                messages.append({"role": message.role, "content": content[:4000]})
        messages.append({"role": "user", "content": question})
        return messages

    @staticmethod
    def _build_messages(
        question: str,
        citations: List[Citation],
        history: List[ChatMessage],
        provider: Provider,
    ) -> List[Dict[str, str]]:
        material_lines: List[str] = []
        used = 0
        for citation in citations:
            block = f"[{citation.n}] 《{citation.title or citation.aweme_id}》" \
                    f"{citation.stamp()}：{citation.text}"
            if used + len(block) > MAX_MATERIAL_CHARS:
                break
            material_lines.append(block)
            used += len(block)

        messages: List[Dict[str, str]] = [
            {"role": "system", "content": prompts.material_system()}
        ]

        # 历史只留最近几轮，且每条截断：上下文预算优先给材料
        recent = [m for m in history if m.role in ("user", "assistant")][-MAX_HISTORY_TURNS * 2:]
        for message in recent:
            content = message.content.strip()
            if not content:
                continue
            messages.append({"role": message.role, "content": content[:1500]})

        material = "\n".join(material_lines)
        messages.append({
            "role": "user",
            "content": f"【材料】\n{material}\n\n【问题】\n{question}",
        })
        return messages
