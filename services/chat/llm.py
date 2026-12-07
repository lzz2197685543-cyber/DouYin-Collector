"""模型供应商客户端：拉模型列表、流式聊天、一次性补全。

协议只实现 OpenAI 兼容（DeepSeek / 硅基流动 / 通义 / Moonshot / 智谱 / OpenAI
都走这个），因为**这一套覆盖了 99% 的国内可用端点**。Gemini 原生协议留了分支，
真要用再补 —— 半吊子实现比明确报错更害人。

流式用的是官方 ``openai`` SDK，它已经处理好 SSE 的边界情况；
拉模型列表也走 SDK（``client.models.list()``），各家的返回格式差异由它抹平。

**Base URL 的 /v1**：SDK 是直接在 base_url 后面拼 ``/chat/completions`` 的，
所以 ``https://api.deepseek.com`` 会打到错的地方。这里不再让用户猜：
先按填的原样请求，404 就自动补一次 ``/v1``（或去掉 ``/v1`` 再试），
成功后把校正过的地址记下来，之后一次命中。
"""

from __future__ import annotations

from typing import Dict, Iterator, List, Optional

from services.chat.models import Provider
from utils.logger import get_logger

log = get_logger("douyin_chat")

DEFAULT_TIMEOUT = 90.0


class LLMError(Exception):
    """调用模型失败（网络、鉴权、额度、参数都可能）。"""


def _is_gateway(exc: Exception) -> bool:
    """502/503/504：网关层报错，换另一个候选地址再试一次可能就对了。"""
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    if status in (502, 503, 504):
        return True
    text = str(exc)
    return any(code in text for code in ("Error code: 502", "Error code: 503", "Error code: 504"))


def _is_404(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    if status == 404:
        return True
    text = str(exc).lower()
    return "404" in text and ("not found" in text or "error code: 404" in text)


def _model_unavailable(exc: Exception) -> bool:
    """供应商不认这个模型名（不是 Base URL 写错）。

    很多中转站对"没开通的模型"也回 404，但 body 是
    ``Model "xxx" is not supported by any configured account``。
    这种错误换 /v1 再试也没用，必须直接告诉用户换模型。
    """
    text = str(exc).lower()
    if "model" not in text:
        return False
    return any(
        marker in text
        for marker in (
            "not supported",
            "model_not_found",
            "does not exist",
            "not found",
            "无可用渠道",
            "模型不存在",
        )
    )


class OpenAICompatClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        model: str = "",
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        #: 实际成功的地址（可能和用户填的差一个 /v1）
        self.active_base = self.base_url
        self.last_tried = self.base_url
        self.api_key = api_key or ""
        self.model = model
        self.timeout = timeout
        self._clients: Dict[str, object] = {}

    # ------------------------------------------------------------------ 基建
    def _bases(self) -> List[str]:
        """候选地址。

        没写路径的（``https://host``）优先试 ``/v1``：OpenAI 兼容端几乎都挂在这里，
        根路径的 ``/chat/completions`` 往往不是聊天接口（有的网关会 404/502）。
        写了 ``/v1`` 的先按原样，再退回根；其它路径原样优先。
        """
        from urllib.parse import urlparse

        path = urlparse(self.base_url).path.rstrip("/")
        if path in ("", "/"):
            candidates = [self.base_url + "/v1", self.base_url]
        elif path.endswith("/v1"):
            candidates = [self.base_url, self.base_url[: -len("/v1")]]
        else:
            candidates = [self.base_url, self.base_url + "/v1"]
        seen = set()
        ordered = []
        for base in candidates:
            base = base.rstrip("/")
            if base and base not in seen:
                seen.add(base)
                ordered.append(base)
        return ordered

    def _client(self, base: str):
        if base in self._clients:
            return self._clients[base]
        if not base:
            raise LLMError("供应商没填 Base URL")
        if not self.api_key:
            raise LLMError("供应商没填 API Key")
        try:
            from openai import OpenAI
        except ImportError as exc:  # pragma: no cover
            raise LLMError("没装 openai：pip install openai") from exc
        try:
            client = OpenAI(
                base_url=base, api_key=self.api_key, timeout=self.timeout, max_retries=1
            )
        except Exception as exc:  # noqa: BLE001
            raise LLMError(f"初始化客户端失败：{type(exc).__name__}: {exc}") from exc
        self._clients[base] = client
        return client

    def _promote(self, base: str) -> None:
        if base != self.base_url:
            log.info("Base URL 自动校正：%s → %s", self.base_url, base)
        self.base_url = base
        self.active_base = base

    # ------------------------------------------------------------------ 模型
    def list_models(self) -> List[Dict[str, str]]:
        last: Optional[Exception] = None
        for base in self._bases():
            self.last_tried = base
            try:
                page = self._client(base).models.list()
            except Exception as exc:  # noqa: BLE001
                if _is_404(exc) or _is_gateway(exc):
                    last = exc
                    continue
                raise LLMError(self._explain(exc, base, "models")) from exc
            self._promote(base)
            page_data = getattr(page, "data", []) or []
            return [
                {"model_id": model_id, "display_name": model_id}
                for item in page_data
                if (model_id := str(getattr(item, "id", "") or "").strip())
            ]
        raise LLMError(self._explain(last, self.last_tried, "models"))

    # ------------------------------------------------------------------ 推理
    def chat_stream(
        self,
        messages: List[Dict[str, str]],
        *,
        temperature: float = 0.3,
        should_stop=None,
    ) -> Iterator[str]:
        model = self.model
        if not model:
            raise LLMError("没选模型")
        stream = None
        last: Optional[Exception] = None
        for base in self._bases():
            self.last_tried = base
            try:
                stream = self._client(base).chat.completions.create(
                    model=model, messages=messages, temperature=temperature, stream=True,
                )
            except Exception as exc:  # noqa: BLE001
                if _model_unavailable(exc):
                    raise LLMError(self._model_explain(model, exc)) from exc
                if _is_404(exc) or _is_gateway(exc):
                    last = exc
                    continue
                raise LLMError(self._explain(exc, base, "chat")) from exc
            self._promote(base)
            break
        if stream is None:
            raise LLMError(self._explain(last, self.last_tried, "chat"))

        try:
            for chunk in stream:
                if should_stop and should_stop():
                    break
                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                delta = getattr(choices[0], "delta", None)
                piece = getattr(delta, "content", None) if delta is not None else None
                if piece:
                    yield piece
        except Exception as exc:  # noqa: BLE001 —— 流到一半断了
            raise LLMError(self._explain(exc, self.base_url, "chat")) from exc

    def complete(self, messages: List[Dict[str, str]], temperature: float = 0.2) -> str:
        model = self.model
        if not model:
            raise LLMError("没选模型")
        response = None
        last: Optional[Exception] = None
        for base in self._bases():
            self.last_tried = base
            try:
                response = self._client(base).chat.completions.create(
                    model=model, messages=messages, temperature=temperature, stream=False,
                )
            except Exception as exc:  # noqa: BLE001
                if _model_unavailable(exc):
                    raise LLMError(self._model_explain(model, exc)) from exc
                if _is_404(exc) or _is_gateway(exc):
                    last = exc
                    continue
                raise LLMError(self._explain(exc, base, "chat")) from exc
            self._promote(base)
            break
        if response is None:
            raise LLMError(self._explain(last, self.last_tried, "chat"))
        choices = getattr(response, "choices", None) or []
        if not choices:
            return ""
        return (getattr(choices[0].message, "content", "") or "").strip()

    # ------------------------------------------------------------------ 错误
    @staticmethod
    def _model_explain(model: str, exc: Exception) -> str:
        detail = " ".join(str(exc).split())
        if len(detail) > 180:
            detail = detail[:180] + "…"
        return (
            f"模型「{model}」不可用：供应商没有给当前账号开通它，或模型名不对。\n"
            f"换一个模型再试（供应商返回：{detail}）"
        )

    @staticmethod
    def _explain(exc: Exception | None, base: str, kind: str) -> str:
        """把 SDK 的异常翻译成人话，并带上实际请求的地址。"""
        if exc is None:
            return "请求失败，没有拿到响应"
        text = f"{type(exc).__name__}: {exc}"
        lowered = str(exc).lower()
        path = "/models" if kind == "models" else "/chat/completions"
        if "401" in lowered or "invalid api key" in lowered or "unauthorized" in lowered:
            return "Key 不对或没权限（401）"
        if _is_404(exc):
            detail = " ".join(str(exc).split())
            if len(detail) > 160:
                detail = detail[:160] + "…"
            return (
                f"Base URL 不对（404）：{base}{path} 不存在。\n"
                f"已自动试过加/去 /v1，仍 404。多数端点要以 /v1 结尾，"
                f"例如 {base}/v1；确认供应商文档里的地址。\n"
                f"供应商返回：{detail}"
            )
        if "timeout" in lowered or "timed out" in lowered:
            return "请求超时：网络或供应商太慢"
        if "429" in lowered or "rate limit" in lowered:
            return "限流/额度不足（429）"
        return text


class GeminiClient:
    """Gemini 原生协议占位。"""

    def __init__(self, **_kwargs) -> None:
        pass

    def list_models(self):  # pragma: no cover
        raise LLMError("Gemini 协议还没实现，先用 OpenAI 兼容的端点")

    def chat_stream(self, *_args, **_kwargs):  # pragma: no cover
        raise LLMError("Gemini 协议还没实现，先用 OpenAI 兼容的端点")

    def complete(self, *_args, **_kwargs):  # pragma: no cover
        raise LLMError("Gemini 协议还没实现，先用 OpenAI 兼容的端点")


def client_for(provider: Provider, model: str = "") -> OpenAICompatClient:
    """按供应商造客户端。``protocol`` 目前只认 openai 系。"""
    protocol = (provider.protocol or "openai").lower()
    if protocol.startswith("gemini"):
        return GeminiClient()  # type: ignore[return-value]
    return OpenAICompatClient(
        provider.base_url, provider.api_key, model=model or provider.name
    )
