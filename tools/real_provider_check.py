"""拿用户自己在「问答」页配好的真实供应商跑一遍：连测试、拉模型、文档问答、自由聊天。

只读配置、只发 2 次对话请求，不改数据库里的供应商，也不打印 Key。

    python tools/real_provider_check.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.chat.models import ChatMessage  # noqa: E402
from services.chat.service import ChatError, ChatService  # noqa: E402
from services.transcribe.store import TranscriptStore  # noqa: E402

PREFERRED_PROVIDER = "codex666ai"
PREFERRED_MODEL = "deepseek-v4.1-flash"


def collect(store: list[str]):
    def on_delta(piece: str) -> None:
        store.append(piece)
    return on_delta


def show(label: str, text: str, limit: int = 600) -> None:
    text = (text or "").strip()
    print(f"\n--- {label}（{len(text)} 字）---")
    print(text[:limit] + ("…" if len(text) > limit else ""))


def markdown_marks(text: str) -> list[str]:
    marks = []
    for name, marker in (
        ("标题", "\n## "), ("列表", "\n- "), ("粗体", "**"),
        ("代码块", "```"), ("表格", "| ---"),
    ):
        if marker in text:
            marks.append(name)
    return marks


def main() -> int:
    service = ChatService()
    providers = service.providers()
    print("供应商：", [(p.name, p.id, p.enabled, p.model_count) for p in providers])
    if not providers:
        print("⛔ 一条供应商都没有，先在「问答」页配。")
        return 1

    provider = next(
        (p for p in providers if p.name == PREFERRED_PROVIDER),
        next((p for p in providers if p.enabled), providers[0]),
    )
    print(f"使用：{provider.name} · {provider.base_url} · Key {provider.masked_key()}")
    failures = 0

    # 1) 测试连接（GET /models）
    try:
        started = time.time()
        message = service.test_provider(provider.id)
        print(f"✅ 测试连接（{time.time() - started:.1f} 秒）：{message}")
    except ChatError as exc:
        failures += 1
        print(f"⛔ 测试连接失败：{exc}")
        print("   Key 是加密存的，如果换过机器/删过 data/.chat_key，需要在「管理…」里重填一次。")

    # 2) 拉模型
    try:
        started = time.time()
        count = service.sync_models(provider.id)
        models = service.models(provider.id)
        print(f"✅ 拉取模型（{time.time() - started:.1f} 秒）：{count} 个")
        print("   模型：", [m.model_id for m in models][:12])
    except ChatError as exc:
        failures += 1
        models = []
        print(f"⛔ 拉取模型失败：{exc}")

    model = PREFERRED_MODEL if any(
        m.model_id == PREFERRED_MODEL for m in models
    ) else (models[0].model_id if models else PREFERRED_MODEL)
    print(f"使用模型：{model}")

    records = TranscriptStore().load_many()
    print(f"本地转写：{len(records)} 条")
    if not records:
        print("⛔ 没有转写缓存，无法测文档问答。")
        return 1

    # 3) 文档问答（带引用）
    question = "这几条视频里，做电商详情页/Agent 的核心做法分别是什么？有哪些具体数字？"
    chunks: list[str] = []
    started = time.time()
    try:
        reply = service.answer(
            question=question,
            scope="set",
            context_key="",
            provider_id=provider.id,
            model=model,
            history=[],
            transcripts=records,
            on_delta=collect(chunks),
        )
        elapsed = time.time() - started
        print(f"✅ 文档问答：{len(reply.content)} 字 · {elapsed:.1f} 秒 · "
              f"引用 {len(reply.citations)} 条 · 模型 {reply.model}")
        print("   引用：", [(c.n, c.aweme_id, c.title[:16]) for c in reply.citations])
        print("   Markdown 标记：", markdown_marks(reply.content) or "无")
        show("回答预览", reply.content)
        if not reply.content.strip():
            failures += 1
            print("⛔ 回答是空的")
        if not reply.citations:
            failures += 1
            print("⛔ 没有引用编号")
        if chunks and "".join(chunks) != reply.content:
            print("ℹ️ 流式片段拼接与最终内容不完全一致（可能被服务端裁剪，非致命）")
        if "[1]" not in reply.content and len(reply.citations) > 1:
            print("ℹ️ 回答里没出现 [1] 标记，模型没按提示加引用编号")
    except ChatError as exc:
        failures += 1
        print(f"⛔ 文档问答失败：{exc}")

    # 4) 自由聊天（无材料）
    chunks = []
    started = time.time()
    try:
        reply = service.answer(
            question="用一句话解释什么是 RAG，再给一个电商场景的例子。",
            scope="free",
            context_key="",
            provider_id=provider.id,
            model=model,
            history=[ChatMessage(role="user", content="你好")],
            transcripts=[],
            on_delta=collect(chunks),
        )
        elapsed = time.time() - started
        print(f"✅ 自由聊天：{len(reply.content)} 字 · {elapsed:.1f} 秒 · "
              f"引用 {len(reply.citations)} 条")
        print("   Markdown 标记：", markdown_marks(reply.content) or "无")
        show("回答预览", reply.content)
        if not reply.content.strip():
            failures += 1
            print("⛔ 自由聊天回答是空的")
        if reply.citations:
            failures += 1
            print("⛔ 自由聊天不应带引用")
    except ChatError as exc:
        failures += 1
        print(f"⛔ 自由聊天失败：{exc}")

    print("\n结论：", "全部通过" if failures == 0 else f"{failures} 项失败")
    return 0 if failures == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
