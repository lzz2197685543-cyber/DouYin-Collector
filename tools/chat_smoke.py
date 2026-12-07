"""问答链路冒烟（不联网也能跑）。

    python tools/chat_smoke.py                      # 只验检索 + 供应商配置
    python tools/chat_smoke.py "豆包 省了多少钱"      # 指定问题
    python tools/chat_smoke.py --ask                 # 有可用 Key 时真的问一次

不联网的部分更重要：检索没效果，接了大模型也只会一本正经地胡说。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from utils.console import setup_console  # noqa: E402

setup_console()

DEFAULT_QUESTIONS = ["豆包做详情页省了多少钱", "多 Agent 协作为什么要分工"]


def main() -> int:
    args = [arg for arg in sys.argv[1:] if not arg.startswith("--")]
    ask = "--ask" in sys.argv

    from services.chat.retrieval import SegmentIndex
    from services.chat.service import ChatError, ChatService
    from services.transcribe.store import TranscriptStore

    records = TranscriptStore().load_many()
    print(f"本地转写：{len(records)} 条")
    if not records:
        print("⛔ 没有转写缓存：先跑 tools/transcribe_smoke.py 或界面里转几条")
        return 2
    for record in records:
        print(f"  · {record.aweme_id} {record.title[:30]:30s} {record.chars:6,d} 字"
              f" · {record.model_name or '?'}")

    index = SegmentIndex(records)
    index.build()
    print(f"\n索引：{index.size} 个窗口")
    for question in (args or DEFAULT_QUESTIONS):
        results = index.search(question, k=4)
        print(f"\n问题：{question}")
        if not results:
            print("  ⛔ 没有命中（检索没效果，接大模型也一样）")
            continue
        for item in results:
            print(f"  [{item.n}] {item.score:5.2f} {item.stamp()} "
                  f"{item.title[:16]:16s} {item.text[:44]}")

    service = ChatService()
    providers = service.providers()
    print(f"\n供应商：{len(providers)} 个")
    for provider in providers:
        models = service.models(provider.id)
        print(f"  · {provider.name} {provider.base_url} "
              f"Key={provider.masked_key() or '未设置'} 模型 {len(models)} 个")
        for model in models[:5]:
            print(f"      - {model.model_id}")

    if not ask:
        print("\n（加 --ask 会真的调一次模型；没配 Key 会直接报错）")
        return 0

    if not providers:
        print("⛔ --ask 需要先配供应商（界面「问答」→ 管理…，或设 DOUYIN_LLM_*）")
        return 2
    provider = providers[0]
    models = service.models(provider.id)
    if not models:
        print("⛔ 这个供应商还没拉到模型")
        return 2
    model = models[0].model_id
    question = args[0] if args else DEFAULT_QUESTIONS[0]
    print(f"\n真问一次：{provider.name} / {model} ← {question}")
    chunks = []
    try:
        reply = service.answer(
            question=question, scope="set", context_key="",
            provider_id=provider.id, model=model, transcripts=records,
            on_delta=lambda piece: (chunks.append(piece), print(piece, end="", flush=True)),
        )
    except ChatError as exc:
        print(f"\n⛔ {exc}")
        return 1
    print(f"\n\n引用 {len(reply.citations)} 条 · 用时 {reply.elapsed_s:.1f} 秒")
    for item in reply.citations:
        print(f"  [{item.n}] {item.stamp()} {item.title[:20]} {item.aweme_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
