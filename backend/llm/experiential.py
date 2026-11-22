"""
llm/experiential.py — Experiential Labs provider for GPT-6 Astra.

OpenAI-compatible Chat Completions against:
  https://api.experientiallabs.ai/v1

gpt-6-astra supported_params (catalog): tools=true, reasoning=true,
temperature=false, top_p=false. Do not send temperature/top_p/num_ctx.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable, List, Optional

import httpx

from llm.config import LLMRuntimeConfig, load_llm_config
from llm.prompts import USER_FALLBACK_REPLY, build_chat_messages, build_system_prompt

logger = logging.getLogger(__name__)

_RETRY_STATUSES = {429, 502, 503, 504}
_MAX_TOOL_ROUNDS = 3


class ExperientialAPIError(Exception):
    """Provider error with an HTTP status if available."""

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


def extract_assistant_text(message: dict) -> str:
    """Parse OpenAI-style message.content into clean spoken text."""
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if content is None:
        content = message.get("refusal")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text") or item.get("content") or ""
                if text:
                    parts.append(str(text))
        return "".join(parts).strip()
    return str(content).strip() if content else ""


class ExperientialLLM:
    """
    Primary Bujji brain: GPT-6 Astra through Experiential Labs.

    generate() matches OllamaLLM so voice, chat, memory, and summariser
    keep working unchanged.
    """

    provider_name = "experiential"

    def __init__(
        self,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        system_prompt: Optional[str] = None,
        timeout_s: Optional[float] = None,
        max_retries: Optional[int] = None,
        reasoning_effort: Optional[str] = None,
        client: Optional[httpx.Client] = None,
        tool_executor: Optional[Callable[[str, str], str]] = None,
        openai_tools: Optional[List[dict]] = None,
        config: Optional[LLMRuntimeConfig] = None,
    ):
        cfg = config or load_llm_config(model_override=model)
        self._cfg = cfg
        self.model = model or cfg.model
        self.base_url = (base_url or cfg.base_url).rstrip("/")
        self._api_key = api_key if api_key is not None else cfg.api_key
        self._timeout_s = timeout_s if timeout_s is not None else cfg.timeout_s
        self._max_retries = max_retries if max_retries is not None else cfg.max_retries
        self._reasoning_effort = reasoning_effort or cfg.reasoning_effort
        self._system_prompt = system_prompt or build_system_prompt()
        self._tool_executor = tool_executor
        self._openai_tools = openai_tools
        self._owns_client = client is None
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        self._client = client or httpx.Client(
            base_url=self.base_url,
            timeout=httpx.Timeout(self._timeout_s),
            headers=headers,
        )
        if not self._api_key:
            logger.error(
                "EXPLABS_API_KEY is not set. Create a key under Settings -> API keys "
                "and export EXPLABS_API_KEY. Conversations will use a spoken fallback "
                "until the key is available."
            )
        else:
            logger.info(
                "[BUJJI LLM] provider=experiential model=%s base_url=%s key=set",
                self.model,
                self.base_url,
            )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def generate(
        self,
        user_message: str,
        history: Optional[List[dict]] = None,
        extra_context: str = "",
        tool_result: Optional[str] = None,
        tool_name: Optional[str] = None,
        detected_language: str = "en",
        _override_system: Optional[str] = None,
    ) -> str:
        if not self._api_key:
            logger.error("[BUJJI LLM] provider=experiential success=false reason=missing_api_key")
            return USER_FALLBACK_REPLY

        messages = build_chat_messages(
            user_message,
            system_prompt=self._system_prompt,
            history=history,
            extra_context=extra_context,
            tool_result=tool_result,
            tool_name=tool_name,
            detected_language=detected_language,
            override_system=_override_system,
        )

        tools = None
        executor = self._tool_executor
        if _override_system is None and not tool_result:
            tools = self._openai_tools
            if tools is None or executor is None:
                tools, executor = self._default_tools(executor)

        t0 = time.time()
        tool_round = 0
        try:
            while True:
                payload: dict[str, Any] = {
                    "model": self.model,
                    "messages": messages,
                }
                if self._reasoning_effort:
                    payload["reasoning_effort"] = self._reasoning_effort
                if tools:
                    payload["tools"] = tools
                    payload["tool_choice"] = "auto"

                data = self._post_chat(payload)
                choice = (data.get("choices") or [{}])[0]
                message = choice.get("message") or {}
                tool_calls = message.get("tool_calls") or []

                if tool_calls and executor and tool_round < _MAX_TOOL_ROUNDS:
                    tool_round += 1
                    messages.append(message)
                    for call in tool_calls:
                        name, args_text, call_id = _parse_tool_call(call)
                        utterance = _utterance_from_args(args_text, user_message)
                        result = executor(name, utterance)
                        logger.info(
                            "[BUJJI LLM] native_tool name=%s round=%d",
                            name,
                            tool_round,
                        )
                        messages.append({
                            "role": "tool",
                            "tool_call_id": call_id,
                            "content": result,
                        })
                    continue

                reply = extract_assistant_text(message)
                latency_ms = (time.time() - t0) * 1000
                logger.info(
                    "[BUJJI LLM] provider=experiential model=%s latency_ms=%.0f "
                    "success=%s tool_calls=%d",
                    self.model,
                    latency_ms,
                    bool(reply),
                    tool_round,
                )
                if not reply:
                    logger.warning("[BUJJI LLM] empty Astra response; using spoken fallback")
                    return USER_FALLBACK_REPLY
                return reply
        except Exception as e:
            latency_ms = (time.time() - t0) * 1000
            logger.error(
                "[BUJJI LLM] provider=experiential model=%s latency_ms=%.0f "
                "success=false error=%s",
                self.model,
                latency_ms,
                _safe_error(e),
            )
            return USER_FALLBACK_REPLY

    def _default_tools(
        self,
        executor: Optional[Callable[[str, str], str]],
    ) -> tuple[Optional[List[dict]], Optional[Callable[[str, str], str]]]:
        try:
            from tools.registry import tool_router
            tools = tool_router.openai_tools()
            if not tools:
                return None, executor
            return tools, executor or tool_router.execute
        except Exception as e:
            logger.debug("Native tool schemas unavailable: %s", e)
            return None, executor

    def _post_chat(self, payload: dict) -> dict:
        last_error: Optional[Exception] = None
        attempts = self._max_retries + 1
        for attempt in range(attempts):
            try:
                response = self._client.post("/chat/completions", json=payload)
            except httpx.TimeoutException as e:
                last_error = ExperientialAPIError("timeout", status_code=None)
                if attempt + 1 >= attempts:
                    raise last_error from e
                time.sleep(0.5 * (2 ** attempt))
                continue
            except httpx.RequestError as e:
                last_error = ExperientialAPIError("network_failure")
                if attempt + 1 >= attempts:
                    raise last_error from e
                time.sleep(0.5 * (2 ** attempt))
                continue

            if response.status_code in _RETRY_STATUSES and attempt + 1 < attempts:
                logger.warning(
                    "[BUJJI LLM] retryable status=%s attempt=%d",
                    response.status_code,
                    attempt + 1,
                )
                time.sleep(0.5 * (2 ** attempt))
                continue

            if response.status_code >= 400:
                raise ExperientialAPIError(
                    _error_message_from_body(response),
                    status_code=response.status_code,
                )

            try:
                data = response.json()
            except json.JSONDecodeError as e:
                raise ExperientialAPIError("malformed_response") from e
            if not isinstance(data, dict) or "choices" not in data:
                raise ExperientialAPIError("malformed_response")
            return data

        raise last_error or ExperientialAPIError("request_failed")


def _parse_tool_call(call: dict) -> tuple[str, str, str]:
    fn = call.get("function") or {}
    name = str(fn.get("name") or call.get("name") or "unknown")
    args_text = fn.get("arguments") or "{}"
    if not isinstance(args_text, str):
        args_text = json.dumps(args_text)
    call_id = str(call.get("id") or name)
    return name, args_text, call_id


def _utterance_from_args(args_text: str, fallback: str) -> str:
    try:
        parsed = json.loads(args_text) if args_text else {}
    except json.JSONDecodeError:
        return fallback
    if isinstance(parsed, dict):
        for key in ("utterance", "query", "text", "input"):
            value = parsed.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return fallback


def _error_message_from_body(response: httpx.Response) -> str:
    try:
        body = response.json()
        err = body.get("error") if isinstance(body, dict) else None
        if isinstance(err, dict):
            code = err.get("code") or ""
            return f"http_{response.status_code}:{code}" if code else f"http_{response.status_code}"
    except Exception:
        pass
    return f"http_{response.status_code}"


def _safe_error(exc: Exception) -> str:
    if isinstance(exc, ExperientialAPIError):
        if exc.status_code:
            return f"{exc} status={exc.status_code}"
        return str(exc)
    return type(exc).__name__
