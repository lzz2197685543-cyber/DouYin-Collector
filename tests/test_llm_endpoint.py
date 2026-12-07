"""真 HTTP 的端到端：本地假模型 + openai SDK + 流式解析 + 引用编号 + 要点 JSON。

这一组和 ``test_chat.py`` 互补：前者把客户端换掉只验编排，
这里走真实 socket，专门抓"SDK 用法写错""SSE 解析不了""Key 错了报错难懂"这类问题。
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from mock_llm import API_KEY, MockLLMServer  # noqa: E402
from services.chat.llm import LLMError, OpenAICompatClient  # noqa: E402
from services.chat.models import Provider  # noqa: E402
from services.chat.service import ChatError, ChatService  # noqa: E402
from services.chat.store import ChatStore  # noqa: E402
from services.transcribe.models import Segment, Transcript  # noqa: E402
from services.transcribe.store import TranscriptStore  # noqa: E402
from services.transcribe.summary import SummaryService  # noqa: E402


@pytest.fixture()
def server():
    with MockLLMServer() as running:
        yield running


def _transcript(aweme_id: str, title: str, lines) -> Transcript:
    segments = [Segment(i * 10, i * 10 + 10, line) for i, line in enumerate(lines)]
    return Transcript(
        aweme_id=aweme_id, title=title, author="作者",
        duration_s=len(lines) * 10, text="".join(lines), segments=segments,
    )


def _service(tmp_path) -> ChatService:
    return ChatService(store=ChatStore(tmp_path / "chat.db"),
                       transcript_store=TranscriptStore(tmp_path / "t"))


def _add_provider(service: ChatService, server, key: str = API_KEY) -> Provider:
    return service.save_provider(Provider(
        name="本地假模型", base_url=server.base_url, api_key=key,
    ))


def test_provider_test_and_model_sync(tmp_path, server):
    service = _service(tmp_path)
    provider = _add_provider(service, server)

    message = service.test_provider(provider.id)
    assert "连接正常" in message
    fresh = service.store.get_provider(provider.id)
    assert fresh.status == "ok"
    assert fresh.last_error == ""
    assert fresh.last_tested_at

    count = service.sync_models(provider.id)
    assert count == 2
    models = service.models(provider.id)
    assert sorted(model.model_id for model in models) == ["mock-chat", "mock-chat-mini"]
    assert service.store.get_provider(provider.id).model_count == 2


def test_bad_key_reports_401(tmp_path, server):
    service = _service(tmp_path)
    provider = _add_provider(service, server, key="sk-wrong")

    with pytest.raises(ChatError) as caught:
        service.test_provider(provider.id)
    message = str(caught.value)
    assert "401" in message or "Key" in message
    fresh = service.store.get_provider(provider.id)
    assert fresh.status == "error"
    assert "401" in fresh.last_error or "Key" in fresh.last_error


def test_answer_streams_and_numbers_citations(tmp_path, server):
    service = _service(tmp_path)
    provider = _add_provider(service, server)
    service.sync_models(provider.id)

    transcripts = [
        _transcript("1", "豆包做详情页", ["用豆包 Agent 做详情页，一个季度省三万块钱。",
                                          "排版和图片都自动生成。"]),
        _transcript("2", "剪辑流程", ["剪映自动字幕先识别再校对。"]),
    ]
    pieces = []
    reply = service.answer(
        question="用什么工具做详情页最省钱",
        scope="set", context_key="",
        provider_id=provider.id, model="mock-chat",
        transcripts=transcripts,
        on_delta=pieces.append,
    )
    assert reply.content
    assert len(pieces) > 3, "流式应该分多片到达"
    assert "[1]" in reply.content
    assert reply.citations, "有 [n] 就必须能对上引用"
    assert reply.citations[0].n == 1
    assert reply.citations[0].aweme_id in {"1", "2"}
    assert reply.elapsed_s > 0


def test_summary_through_http(tmp_path, server):
    client = OpenAICompatClient(server.base_url, API_KEY, model="mock-chat")
    service = SummaryService(client.complete, model="mock-chat")
    transcript = _transcript(
        "3", "AI 设计", ["我用 Agent 做详情页，一个季度省 30000 元。", "客户直接看排版就行。"],
    )
    summary = service.summarize(transcript)
    assert summary["一句话总结"]
    assert summary["要点"]
    assert isinstance(summary["要点"], list)
    assert summary["涉及数据"], "材料里有数字，抽取字段不该为空"


def test_no_key_seeded_hint(tmp_path):
    """没有 Key 的供应商在界面上要给出可操作的下一步（这里只验模型层的错误话术）。"""
    client = OpenAICompatClient("http://127.0.0.1:1/v1", "", model="x")
    with pytest.raises(Exception) as caught:
        client.list_models()
    assert "API Key" in str(caught.value)


def test_base_url_without_v1_is_corrected_and_saved(tmp_path, server):
    """用户只填 https://host：应自动补 /v1、把校正后的地址写回供应商。"""
    service = _service(tmp_path)
    root_base = server.base_url.removesuffix("/v1")
    provider = service.save_provider(Provider(
        name="只填了域名", base_url=root_base, api_key=API_KEY,
    ))
    assert provider.base_url == root_base

    count = service.sync_models(provider.id)
    assert count == 2
    fresh = service.store.get_provider(provider.id)
    assert fresh.base_url == server.base_url

    reply = service.answer(
        question="你好", scope="free", context_key="", provider_id=provider.id,
        model="mock-chat", history=[], transcripts=[],
    )
    assert reply.content
    assert reply.citations == []


def test_bases_try_v1_first_when_path_missing():
    client = OpenAICompatClient("https://example.com", "k")
    assert client._bases() == ["https://example.com/v1", "https://example.com"]

    client = OpenAICompatClient("https://example.com/v1", "k")
    assert client._bases() == ["https://example.com/v1", "https://example.com"]


class _ModelNotFound(Exception):
    status_code = 404

    def __str__(self) -> str:  # noqa: D105
        return (
            'Error code: 404 - {"error":{"message":"Model \\"deepseek-v4-flash\\" '
            'is not supported by any configured account in this group"}}'
        )


def test_model_404_is_reported_as_model_not_base_url(monkeypatch):
    """供应商对未开通的模型也回 404，别误导成 Base URL 写错。"""
    client = OpenAICompatClient("https://api.example.com/v1", "k", model="deepseek-v4-flash")

    def boom(**_kwargs):
        raise _ModelNotFound()

    fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=boom)))
    monkeypatch.setattr(client, "_client", lambda base: fake)

    with pytest.raises(LLMError) as caught:
        client.complete([{"role": "user", "content": "hi"}])
    text = str(caught.value)
    assert "模型「deepseek-v4-flash」不可用" in text
    assert "not supported" in text
    assert "Base URL 不对" not in text


def test_route_404_still_mentions_base_url(monkeypatch):
    client = OpenAICompatClient("https://api.example.com/v1", "k", model="m1")

    class _Route404(Exception):
        status_code = 404

        def __str__(self) -> str:  # noqa: D105
            return "Error code: 404 - Not Found"

    def boom(**_kwargs):
        raise _Route404()

    fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=boom)))
    monkeypatch.setattr(client, "_client", lambda base: fake)

    with pytest.raises(LLMError) as caught:
        client.complete([{"role": "user", "content": "hi"}])
    assert "Base URL 不对（404）" in str(caught.value)
