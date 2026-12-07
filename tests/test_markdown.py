"""Markdown 渲染与自由聊天的单元测试（不开窗口、不联网）。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from gui.markdown import parse  # noqa: E402
from services.chat.models import Provider  # noqa: E402
from services.chat.service import ChatService  # noqa: E402
from services.chat.store import ChatStore  # noqa: E402
from services.transcribe.store import TranscriptStore  # noqa: E402


def _tags(markdown: str) -> list[str]:
    return [tag for _text, tag in parse(markdown)]


def _text_of(markdown: str) -> str:
    return "".join(text for text, _tag in parse(markdown))


def test_headings_and_paragraphs():
    tags = _tags("# 标题\n\n正文\n")
    assert "h1" in tags
    assert "assistant" in tags
    assert "标题" in _text_of("# 标题\n")


def test_bullets_and_ordered_lists():
    tags = _tags("- 第一条\n- 第二条\n1. 甲\n2. 乙\n")
    assert tags.count("bullet") == 4
    text = _text_of("1. 甲\n")
    assert "1." in text and "甲" in text


def test_inline_bold_code_and_link():
    segments = parse("这是 **重点** 和 `x=1`，见 [文档](https://a.b/c)\n")
    tags = [tag for _t, tag in segments]
    assert "bold" in tags and "code" in tags and "link" in tags and "link_url" in tags
    assert "https://a.b/c" in _text_of("见 [文档](https://a.b/c)\n")


def test_fenced_code_block_kept_verbatim():
    md = "```python\nprint('hi')\n```\n"
    segments = parse(md)
    assert segments[0][1] == "codeblock"
    assert "print('hi')" in segments[0][0]


def test_table_rendered_monospace():
    md = "| 列一 | 列二 |\n| --- | --- |\n"
    assert _tags(md).count("table") == 2


def test_empty_markdown_is_safe():
    segments = parse("")
    assert all(tag == "assistant" for _text, tag in segments)
    assert "".join(text for text, _tag in segments).strip() == ""


def test_free_chat_needs_no_transcripts(tmp_path):
    service = ChatService(
        store=ChatStore(tmp_path / "chat.db"),
        transcript_store=TranscriptStore(tmp_path / "t"),
    )
    service.store.save_provider(Provider(
        name="假", base_url="http://127.0.0.1:9/v1", api_key="k",
    ))
    provider = service.providers()[0]
    messages = service._build_free_messages("你好", [])  # noqa: SLF001
    assert messages[0]["role"] == "system"
    assert "不要输出引用编号" in messages[0]["content"]
    assert messages[-1] == {"role": "user", "content": "你好"}
    assert provider.id
