"""问答的单元测试：检索、供应商配置、会话落库、流式编排。

不连真实模型：``client_for`` 被换成假客户端，重点验证
"检索到的材料有没有正确带进 prompt、引用编号对不对、失败会不会吞掉"。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.chat import secret  # noqa: E402
from services.chat.llm import LLMError  # noqa: E402
from services.chat.models import ChatMessage, Provider  # noqa: E402
from services.chat.retrieval import SegmentIndex, build_windows, tokenize  # noqa: E402
from services.chat.service import ChatError, ChatService  # noqa: E402
from services.chat.store import ChatStore  # noqa: E402
from services.transcribe.models import Segment, Transcript  # noqa: E402
from services.transcribe.store import TranscriptStore  # noqa: E402


def _transcript(aweme_id: str, title: str, lines):
    segments = []
    for index, line in enumerate(lines):
        segments.append(Segment(index * 10, index * 10 + 10, line))
    return Transcript(
        aweme_id=aweme_id, title=title, author="作者",
        duration_s=len(lines) * 10, text="".join(lines), segments=segments,
    )


# ---------------------------------------------------------------- 检索
def test_tokenize_drops_stopwords_and_short():
    tokens = tokenize("我们的这个豆包 Agent 非常好用")
    assert "豆包" in [t.lower() for t in tokens] or "豆包" in tokens
    assert "我们" not in tokens
    assert "的" not in tokens


def test_build_windows_merges_small_segments():
    segments = [Segment(i * 5, i * 5 + 5, "一二三四五") for i in range(12)]
    windows = build_windows(segments)
    assert windows
    assert all(window.end > window.start for window in windows)
    # 25 秒窗口：12×5=60 秒 → 至少 2 段
    assert len(windows) >= 2
    assert windows[0].start == 0


def test_segment_index_search_and_numbering():
    index = SegmentIndex([
        _transcript("1", "豆包做详情页", ["用豆包 Agent 做详情页，一个季度省三万块钱。",
                                          "另外还讲了排版和图片的细节。"]),
        _transcript("2", "剪映教程", ["剪映的自动字幕很好用，先导入素材再识别。"]),
    ])
    index.build()
    results = index.search("豆包 详情页 省多少钱", k=3)
    assert results
    assert results[0].aweme_id == "1"
    assert results[0].n == 1
    assert all(item.n == position for position, item in enumerate(results, start=1))


def test_segment_index_empty_is_safe():
    index = SegmentIndex([])
    index.build()
    assert index.search("随便问问") == []


# ---------------------------------------------------------------- 密钥
def test_secret_roundtrip(monkeypatch, tmp_path):
    monkeypatch.setattr(secret, "KEY_FILE", tmp_path / ".key")
    token = secret.encrypt("sk-abcdef123456")
    assert token and token != "sk-abcdef123456"
    assert secret.decrypt(token) == "sk-abcdef123456"
    assert secret.decrypt("坏密文") == ""
    assert secret.mask("sk-abcdef123456") == "sk-a****3456"


# ---------------------------------------------------------------- 存储
@pytest.fixture()
def store(tmp_path):
    return ChatStore(tmp_path / "chat.db")


def test_provider_crud_and_key_not_plaintext(store):
    provider = store.save_provider(Provider(name="DeepSeek", base_url="https://api.deepseek.com/v1",
                                            api_key="sk-secret-value"))
    assert provider.id
    rows = store.list_providers()
    assert len(rows) == 1
    assert rows[0].api_key == "sk-secret-value"  # 读出来是明文（内存里要用）
    raw = store.path.read_bytes()
    assert b"sk-secret-value" not in raw  # 但库里是密文

    # 只改名字、不填 key：不能把 key 清空
    provider.name = "DeepSeek 改名"
    provider.api_key = ""
    saved = store.save_provider(provider)
    assert saved.name == "DeepSeek 改名"
    assert saved.api_key == "sk-secret-value"

    store.delete_provider(provider.id)
    assert store.list_providers() == []


def test_models_upsert_marks_missing_unavailable(store):
    provider = store.save_provider(Provider(name="P", base_url="https://x/v1", api_key="k"))
    store.upsert_models(provider.id, [{"model_id": "a"}, {"model_id": "b"}])
    assert len(store.list_models(provider.id)) == 2
    store.upsert_models(provider.id, [{"model_id": "a"}])
    status = {m.model_id: m.available for m in store.list_models(provider.id)}
    assert status == {"a": True, "b": False}


def test_model_enable_toggle(store):
    provider = store.save_provider(Provider(name="P", base_url="https://x/v1", api_key="k"))
    store.upsert_models(provider.id, [{"model_id": "a"}])
    store.set_model_enabled(provider.id, "a", False)
    models = store.list_models(provider.id)
    assert models[0].enabled is False


def test_conversation_and_messages(store):
    conv = store.create_conversation(title="测试", scope="video", context_key="1",
                                     provider_id="p", model_id="m")
    store.add_message(conv.id, ChatMessage(role="user", content="问题"))
    store.add_message(conv.id, ChatMessage(role="assistant", content="回答"))
    messages = store.list_messages(conv.id)
    assert [m.role for m in messages] == ["user", "assistant"]
    assert store.get_conversation(conv.id).title == "测试"
    store.update_conversation(conv.id, title="改名")
    assert store.get_conversation(conv.id).title == "改名"
    store.delete_conversation(conv.id)
    assert store.list_messages(conv.id) == []


# ---------------------------------------------------------------- 服务编排
class _FakeClient:
    def __init__(self, pieces=("你好", "，我是助手")):
        self.pieces = pieces
        self.last_messages = None

    def chat_stream(self, messages, should_stop=None, **_kw):
        self.last_messages = messages
        for piece in self.pieces:
            yield piece

    def complete(self, messages, temperature=0.2):
        return '{"一句话总结": "假要点"}'


def _service(tmp_path, monkeypatch, client=None):
    fake = client or _FakeClient()
    monkeypatch.setattr("services.chat.service.client_for", lambda provider, model="": fake)
    store = ChatStore(tmp_path / "chat.db")
    transcripts = TranscriptStore(tmp_path / "t")
    service = ChatService(store=store, transcript_store=transcripts)
    provider = store.save_provider(Provider(name="P", base_url="https://x/v1", api_key="k"))
    store.upsert_models(provider.id, [{"model_id": "m1"}])
    return service, store, transcripts, provider, fake


def test_answer_streams_and_carries_citations(tmp_path, monkeypatch):
    service, store, transcripts, provider, fake = _service(tmp_path, monkeypatch)
    item = _transcript("1", "豆包", ["用豆包做详情页可以省三万块。"])
    deltas = []
    reply = service.answer(
        question="省了多少钱", scope="video", context_key="1",
        provider_id=provider.id, model="m1", transcripts=[item],
        on_delta=deltas.append,
    )
    assert reply.content == "你好，我是助手"
    assert reply.citations and reply.citations[0].aweme_id == "1"
    assert deltas == ["你好", "，我是助手"]
    # 材料进 prompt
    prompt = fake.last_messages[-1]["content"]
    assert "省三万" in prompt
    assert "[1]" in prompt


def test_answer_without_transcripts_raises(tmp_path, monkeypatch):
    service, _store, _t, provider, _fake = _service(tmp_path, monkeypatch)
    with pytest.raises(ChatError):
        service.answer(question="问", scope="set", context_key="",
                       provider_id=provider.id, model="m1", transcripts=[])


def test_answer_without_provider_raises(tmp_path, monkeypatch):
    service = ChatService(store=ChatStore(tmp_path / "chat.db"),
                          transcript_store=TranscriptStore(tmp_path / "t"))
    with pytest.raises(ChatError):
        service.answer(question="问", scope="video", context_key="1",
                       provider_id="missing", model="m1",
                       transcripts=[_transcript("1", "t", ["内容"])])


def test_provider_validation(tmp_path, monkeypatch):
    service, *_ = _service(tmp_path, monkeypatch)
    with pytest.raises(ChatError):
        service.save_provider(Provider(name="", base_url="https://x/v1"))
    with pytest.raises(ChatError):
        service.save_provider(Provider(name="P", base_url="api.x.com"))


def test_summarizer_uses_same_provider(tmp_path, monkeypatch):
    service, _store, _t, provider, _fake = _service(tmp_path, monkeypatch)
    summarizer = service.summarizer(provider.id, "m1")
    assert summarizer is not None
    result = summarizer.summarize(_transcript("1", "t", ["有口播内容"]))
    assert result["一句话总结"] == "假要点"


def test_llm_error_is_wrapped(tmp_path, monkeypatch):
    class _Boom(_FakeClient):
        def chat_stream(self, messages, should_stop=None, **_kw):
            raise LLMError("Key 不对或没权限（401）")
            yield  # pragma: no cover

    service, _store, _t, provider, _fake = _service(tmp_path, monkeypatch, _Boom())
    with pytest.raises(ChatError) as excinfo:
        service.answer(question="问", scope="video", context_key="1",
                       provider_id=provider.id, model="m1",
                       transcripts=[_transcript("1", "t", ["内容"])])
    assert "401" in str(excinfo.value)


# ---------------------------------------------------------------- 环境变量兜底
def test_seed_from_env_only_when_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("DOUYIN_LLM_API_KEY", "sk-env")
    monkeypatch.setenv("DOUYIN_LLM_BASE_URL", "https://env.example/v1")
    monkeypatch.setenv("DOUYIN_LLM_MODEL", "env-model")
    service = ChatService(store=ChatStore(tmp_path / "chat.db"),
                          transcript_store=TranscriptStore(tmp_path / "t"))
    providers = service.providers()
    assert len(providers) == 1
    assert providers[0].name == "环境变量"
    assert providers[0].api_key == "sk-env"
    models = service.models(providers[0].id)
    assert [m.model_id for m in models] == ["env-model"]

    # 用户自己配过之后，环境变量不再覆盖
    service.store.save_provider(Provider(name="自己的", base_url="https://x/v1", api_key="k"))
    names = [p.name for p in service.providers()]
    assert "自己的" in names
    assert len(names) == 2
