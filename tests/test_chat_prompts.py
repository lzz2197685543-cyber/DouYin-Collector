"""提示词可配置 + 指定视频问答。

配置走内存里的假 config_store，不碰真实 data/config.json。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.chat import prompts  # noqa: E402
from services.chat.models import Provider  # noqa: E402
from services.chat.service import ChatError, ChatService  # noqa: E402
from services.chat.store import ChatStore  # noqa: E402
from services.transcribe.models import Segment, Transcript  # noqa: E402
from services.transcribe.store import TranscriptStore  # noqa: E402
from services.transcribe.summary import SummaryService  # noqa: E402


class _FakeClient:
    def __init__(self) -> None:
        self.messages = []

    def chat_stream(self, messages, **_kwargs):
        self.messages.append(list(messages))
        yield "回答"

    def complete(self, messages, **_kwargs):
        return "要点"


def _transcript(aweme_id: str, title: str, text: str) -> Transcript:
    return Transcript(
        aweme_id=aweme_id, title=title, author="作者", duration_s=30.0,
        text=text, segments=[Segment(0.0, 30.0, text)],
    )


def _service(tmp_path, monkeypatch, fake) -> ChatService:
    monkeypatch.setattr(
        "services.chat.service.client_for", lambda provider, model="": fake
    )
    store = ChatStore(tmp_path / "chat.db")
    service = ChatService(store=store, transcript_store=TranscriptStore(tmp_path / "t"))
    provider = store.save_provider(
        Provider(name="测试", base_url="https://example.com/v1", api_key="sk-x")
    )
    store.upsert_models(provider.id, [{"model_id": "m1"}])
    return service


@pytest.fixture()
def fake_config(monkeypatch):
    data: dict = {}

    def load():
        return dict(data)

    def save(conf):
        data.clear()
        data.update(conf)

    monkeypatch.setattr("utils.config_store.load", load)
    monkeypatch.setattr("utils.config_store.save", save)
    return data


def test_default_prompts_used_when_empty(fake_config):
    assert prompts.material_system() == prompts.DEFAULT_MATERIAL
    assert prompts.free_system() == prompts.DEFAULT_FREE


def test_custom_prompts_roundtrip_and_reset(fake_config):
    prompts.save("只回答一个字。", "像朋友一样聊天。")
    assert prompts.material_system() == "只回答一个字。"
    assert prompts.free_system() == "像朋友一样聊天。"
    prompts.reset()
    assert prompts.material_system() == prompts.DEFAULT_MATERIAL
    assert prompts.free_system() == prompts.DEFAULT_FREE


def test_answer_uses_custom_material_prompt(tmp_path, monkeypatch, fake_config):
    fake = _FakeClient()
    service = _service(tmp_path, monkeypatch, fake)
    prompts.save("你是严格的审稿人，只输出要点。", "")
    provider = service.providers()[0]

    reply = service.answer(
        question="讲了什么", scope="set", context_key="",
        provider_id=provider.id, model="m1",
        transcripts=[_transcript("1", "甲", "豆包 Agent 做详情页，省了三万。")],
    )
    assert reply.content == "回答"
    system = fake.messages[0][0]
    assert system["role"] == "system"
    assert "严格的审稿人" in system["content"]


def test_answer_uses_custom_free_prompt(tmp_path, monkeypatch, fake_config):
    fake = _FakeClient()
    service = _service(tmp_path, monkeypatch, fake)
    prompts.save("", "你是产品经理，三句话以内。")
    provider = service.providers()[0]

    service.answer(
        question="什么是 RAG", scope="free", context_key="",
        provider_id=provider.id, model="m1", transcripts=[],
    )
    system = fake.messages[0][0]
    assert "产品经理" in system["content"]
    assert "引用" not in system["content"]


def test_pick_scope_only_uses_given_transcripts(tmp_path, monkeypatch, fake_config):
    fake = _FakeClient()
    service = _service(tmp_path, monkeypatch, fake)
    provider = service.providers()[0]

    picked = [
        _transcript("1", "甲", "甲视频讲豆包 Agent 做详情页，省三万。"),
        _transcript("2", "乙", "乙视频讲剪映自动字幕怎么用。"),
    ]
    reply = service.answer(
        question="豆包 Agent 省了多少钱", scope="pick", context_key="",
        provider_id=provider.id, model="m1", transcripts=picked, top_k=6,
    )
    assert reply.citations
    assert {c.aweme_id for c in reply.citations} <= {"1", "2"}
    assert "甲视频" in fake.messages[0][-1]["content"] or "豆包" in fake.messages[0][-1]["content"]


def test_pick_scope_without_transcripts_raises(tmp_path, monkeypatch, fake_config):
    service = _service(tmp_path, monkeypatch, _FakeClient())
    provider = service.providers()[0]
    with pytest.raises(ChatError):
        service.answer(
            question="随便问问", scope="pick", context_key="",
            provider_id=provider.id, model="m1", transcripts=[],
        )


def test_summary_user_prompt_default_and_custom(fake_config):
    assert prompts.summary_user_template() == prompts.DEFAULT_SUMMARY_USER

    prompts.save("", "", "视频《{title}》讲了什么？\n{text}")
    assert "视频《{title}》" in prompts.summary_user_template()

    service = SummaryService(lambda messages, temperature: "{}")
    transcript = _transcript("1", "豆包详情页", "省了三万块。")
    messages = service.build_messages(transcript)
    user = messages[1]["content"]
    assert "《豆包详情页》" in user
    assert "省了三万块。" in user
    assert "{text}" not in user
    assert "{title}" not in user


def test_summary_prompt_without_text_placeholder_appends_full_text(fake_config):
    prompts.save("", "", "只输出 JSON，不要解释。")

    service = SummaryService(lambda messages, temperature: "{}")
    transcript = _transcript("1", "标题", "第一段。第二段。")
    user = service.build_messages(transcript)[1]["content"]
    assert user.startswith("只输出 JSON")
    assert "转写全文：" in user
    assert "第一段。第二段。" in user


def test_summary_prompt_with_json_braces_is_not_broken(fake_config):
    template = '按这个结构输出 {"一句话总结": "x"}\n{text}'
    prompts.save("", "", template)

    service = SummaryService(lambda messages, temperature: "{}")
    user = service.build_messages(_transcript("1", "标题", "正文"))[1]["content"]
    assert '{"一句话总结": "x"}' in user


def test_summary_prompt_reset(fake_config):
    prompts.save("", "", "自定义")
    prompts.reset()
    assert prompts.summary_user_template() == prompts.DEFAULT_SUMMARY_USER
    assert prompts.custom() == {"material": "", "free": "", "summary": ""}
