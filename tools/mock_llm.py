"""本地假模型：OpenAI 兼容的最小实现，用来在没有 API Key 时把链路跑通。

它不是玩具 —— 转写要点、问答、引用编号都真的经过 HTTP + SSE，
所以能验证「供应商配置 / 拉模型 / 流式输出 / 引用解析」整条链路。

    python tools/mock_llm.py                  # 默认 127.0.0.1:8899
    python tools/mock_llm.py --port 9001

然后在界面「问答」→ 管理… → 新建：

    名称    本地假模型
    Base    http://127.0.0.1:8899/v1
    Key     sk-mock-local
    模型    mock-chat（点「拉取模型」就有）

它只会基于"喂进来的材料"复述和计数，不会真的推理 —— 所以**别拿它的输出当结论**，
它的用途是证明管道没漏。
"""

from __future__ import annotations

import argparse
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple

MODEL_IDS = ("mock-chat", "mock-chat-mini")
API_KEY = "sk-mock-local"

#: 材料里的引用编号，[1] [2] …
CITE_MARK = re.compile(r"^\[(\d+)\]", re.MULTILINE)
#: 阿拉伯数字/金额
NUMBERS = re.compile(r"\d+(?:\.\d+)?\s*(?:元|万|千|亿|%|秒|分钟|个|条|天|倍)?")


def _last_user_content(payload: Dict[str, Any]) -> str:
    for message in reversed(payload.get("messages") or []):
        if message.get("role") == "user":
            return str(message.get("content") or "")
    return ""


def _split_material(content: str) -> Tuple[str, str]:
    """把「【材料】…【问题】…」拆开。"""
    if "【问题】" in content:
        material, _, question = content.partition("【问题】")
        material = material.replace("【材料】", "", 1)
        return material.strip(), question.strip()
    return "", content.strip()


def _summarize(transcript: str) -> Dict[str, Any]:
    """从转写全文里抽一个'看着像要点'的结构（只做抽取，不做理解）。"""
    text = re.sub(r"\s+", "", transcript)
    sentences = [part for part in re.split(r"[。！？!?]", text) if part.strip()]
    head = (sentences[0] if sentences else text)[:40]
    numbers = [match.group(0) for match in NUMBERS.finditer(text)]
    tools = [name for name in ("豆包", "Agent", "AI", "剪映", "抖音", "GPT", "DeepSeek")
             if name.lower() in text.lower()]
    points = [(sentence[:38] + "…") if len(sentence) > 38 else sentence
              for sentence in sentences[:4]]
    return {
        "一句话总结": head or "（材料为空）",
        "主题": (points[0][:12] if points else "内容"),
        "要点": points or ["材料里没有可用句子"],
        "涉及数据": numbers[:4],
        "提到的工具": tools,
        "可执行建议": ["先照搬流程，再替换成自己的产品"],
        "金句": [sentences[0][:40]] if sentences else [],
    }


def _reply_text(payload: Dict[str, Any]) -> str:
    content = _last_user_content(payload)
    if "严格 JSON" in content or "一句话总结" in content:
        _, question = _split_material(content)
        transcript = question.split("转写全文：", 1)[-1]
        return json.dumps(_summarize(transcript), ensure_ascii=False)

    material, question = _split_material(content)
    marks = [int(value) for value in CITE_MARK.findall(material)] or [1]
    excerpt = re.sub(r"\s+", "", material.split("\n")[0])[:48] if material else ""

    lines = [f"## 关于「{question[:24]}」", ""]
    if material:
        lines += [
            f"材料里最相关的一段是 [1]：**{excerpt}…**[1]",
            "",
            "- 先看它给的结论，再核对数字",
            "- 有对比需求的话，按视频分开问",
        ]
        if len(marks) > 1:
            lines += [f"- 另一段材料 [2] 讲的是不同场景，可以放在一起对比。[2]"]
        lines += ["", "```text", "示例：把上面的做法换成自己的产品再跑一遍", "```", ""]
    else:
        lines += [
            "这是**自由聊天**模式，没有检索转写材料，我按自己的知识回答。",
            "",
            "1. 先给结论：这是一段演示文本。",
            "2. 再给依据：这一段由本地假模型生成。",
            "",
            "> 提示：真实模型的回答会更有内容。",
            "",
        ]
    lines.append("（以上由本地假模型生成，只用于验证链路，不是真实结论。）")
    return "\n".join(lines)


class _Handler(BaseHTTPRequestHandler):
    server_version = "MockLLM/1.0"

    # ---------------------------------------------------------------- 工具
    def _json(self, status: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        header = self.headers.get("Authorization", "")
        return header.strip() == f"Bearer {API_KEY}"

    def _read_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}

    def log_message(self, fmt: str, *args: Any) -> None:  # 静音
        return

    # ---------------------------------------------------------------- 路由
    def do_GET(self) -> None:  # noqa: N802
        if not self._authorized():
            self._json(401, {"error": {"message": "invalid api key", "type": "auth_error"}})
            return
        if self.path.rstrip("/").endswith("/models"):
            self._json(200, {
                "object": "list",
                "data": [
                    {"id": model, "object": "model", "created": int(time.time()), "owned_by": "mock"}
                    for model in MODEL_IDS
                ],
            })
            return
        self._json(404, {"error": {"message": f"unknown path {self.path}"}})

    def do_POST(self) -> None:  # noqa: N802
        if not self._authorized():
            self._json(401, {"error": {"message": "invalid api key", "type": "auth_error"}})
            return
        payload = self._read_body()
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._json(404, {"error": {"message": f"unknown path {self.path}"}})
            return

        model = payload.get("model") or MODEL_IDS[0]
        text = _reply_text(payload)
        if payload.get("stream"):
            self._stream(model, text)
        else:
            self._json(200, {
                "id": "chatcmpl-mock", "object": "chat.completion", "created": int(time.time()),
                "model": model,
                "choices": [{
                    "index": 0, "finish_reason": "stop",
                    "message": {"role": "assistant", "content": text},
                }],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            })

    def _stream(self, model: str, text: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

        def send(chunk: Dict[str, Any]) -> None:
            self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()

        base = {"id": "chatcmpl-mock", "object": "chat.completion.chunk",
                "created": int(time.time()), "model": model}
        for index in range(0, len(text), 6):
            send({**base, "choices": [{
                "index": 0, "delta": {"content": text[index:index + 6]}, "finish_reason": None,
            }]})
            time.sleep(0.01)
        send({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


class MockLLMServer:
    """线程版假服务，测试里直接 ``with MockLLMServer() as server:``。"""

    def __init__(self, port: int = 0) -> None:
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.port = self.httpd.server_address[1]

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def start(self) -> "MockLLMServer":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)

    def __enter__(self) -> "MockLLMServer":
        return self.start()

    def __exit__(self, *_exc: Any) -> None:
        self.stop()


def main(argv: Optional[List[str]] = None) -> int:
    global API_KEY
    parser = argparse.ArgumentParser(description="本地 OpenAI 兼容假模型")
    parser.add_argument("--port", type=int, default=8899)
    parser.add_argument("--key", default=API_KEY)
    args = parser.parse_args(argv)
    API_KEY = args.key

    server = MockLLMServer(port=args.port)
    print(f"假模型已启动：{server.base_url}")
    print(f"  API Key：{API_KEY}")
    print(f"  模型：{', '.join(MODEL_IDS)}")
    print("  在「问答」→ 管理… 里照这个填，然后拉取模型。Ctrl+C 退出。")
    try:
        server.httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
