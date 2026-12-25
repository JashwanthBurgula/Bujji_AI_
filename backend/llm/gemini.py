"""
Gemini LLM provider for Bujji.

Uses Google's current Interactions API through the google-genai SDK.
Preserves Bujji's existing LLM.generate(...) interface so the rest
of the backend does not need to change.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Callable, List, Optional

from dotenv import load_dotenv
from google import genai
from google.genai import types

from llm.api_pool import get_gemini_pool
from llm.config import LLMRuntimeConfig, load_llm_config
from llm.prompts import (
    USER_FALLBACK_REPLY,
    build_chat_messages,
    build_system_prompt,
)

import pathlib
_b_env = pathlib.Path(__file__).resolve().parent.parent / ".env"
if _b_env.is_file():
    load_dotenv(_b_env)
load_dotenv()

logger = logging.getLogger(__name__)

_RETRY_EXCEPTIONS = (Exception,)
_MAX_TOOL_ROUNDS = 3


GEMINI_HTTP_TIMEOUT_MS = 10000  # Google GenAI API minimum deadline is 10s (6000ms returns HTTP 400)


class GeminiLLM:
    """
    Gemini-backed implementation of Bujji's common LLM interface.
    """

    provider_name = "gemini"

    def __init__(
        self,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        system_prompt: Optional[str] = None,
        timeout_s: Optional[float] = None,
        max_retries: Optional[int] = None,
        reasoning_effort: Optional[str] = None,
        client=None,
        tool_executor: Optional[Callable[[str, str], str]] = None,
        openai_tools: Optional[List[dict]] = None,
        config: Optional[LLMRuntimeConfig] = None,
    ):
        cfg = config or load_llm_config(model_override=model)

        self._cfg = cfg
        self.model = model or cfg.model
        self._pool = get_gemini_pool()
        pool_entry = self._pool.get_key()
        if api_key is not None:
            self._api_key = api_key
        elif pool_entry:
            self._api_key = pool_entry.key
        else:
            self._api_key = os.getenv("GEMINI_API_KEY", "")

        self._timeout_s = timeout_s if timeout_s is not None else cfg.timeout_s
        self._max_retries = max_retries if max_retries is not None else cfg.max_retries
        self._reasoning_effort = reasoning_effort or cfg.reasoning_effort
        self._system_prompt = system_prompt or build_system_prompt()
        self._tool_executor = tool_executor
        self._openai_tools = openai_tools

        if client is not None:
            self._client = client
        else:
            if not self._api_key:
                raise RuntimeError(
                    "GEMINI_API_KEY is not configured in backend/.env"
                )

            self._client = self._create_genai_client(self._api_key)

        logger.info(
            "[BUJJI LLM] provider=gemini model=%s key=%s pool_size=%d",
            self.model,
            "configured" if self._api_key else "none",
            self._pool.pool_size,
        )

    def _create_genai_client(self, key: str):
        return genai.Client(
            api_key=key,
            http_options=types.HttpOptions(
                timeout=GEMINI_HTTP_TIMEOUT_MS,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )

    def close(self) -> None:
        """
        google-genai client does not require the explicit httpx close()
        pattern used by the old Experiential provider.
        """
        return None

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

        if not self._api_key and self._client is None:
            logger.error(
                "[BUJJI LLM] provider=gemini success=false reason=missing_api_key"
            )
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

        # Convert the existing Bujji/OpenAI-style internal messages
        # into a single text input for the first Gemini integration pass.
        system_text = ""
        user_and_history = []

        for msg in messages:
            role = msg.get("role")
            content = msg.get("content", "")

            if role == "system":
                system_text += str(content)
            elif role == "user":
                user_and_history.append(f"User: {content}")
            elif role == "assistant":
                user_and_history.append(f"Bujji: {content}")
            else:
                user_and_history.append(f"{role}: {content}")

        input_text = "\n\n".join(user_and_history).strip()

        if not input_text:
            input_text = user_message

        attempts = max(0, min(self._max_retries, 4)) + 1
        last_error: Optional[Exception] = None
        fallback_models = [self.model]
        for cand in ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite"):
            if cand not in fallback_models:
                fallback_models.append(cand)

        for attempt in range(attempts):
            started = time.time()
            active_model = fallback_models[attempt % len(fallback_models)] if attempt > 0 else self.model

            # 1. Primary path: models.generate_content (blazingly fast ~1.2s, reliable production API)
            try:
                config = types.GenerateContentConfig(
                    system_instruction=system_text or self._system_prompt,
                )
                resp = self._client.models.generate_content(
                    model=active_model,
                    contents=input_text,
                    config=config,
                )
                reply = (resp.text or "").strip()
                if reply:
                    latency_ms = (time.time() - started) * 1000
                    self._pool.report_success(self._api_key)
                    logger.info(
                        "[BUJJI LLM] provider=gemini model=%s latency_ms=%.0f success=True (generate_content)",
                        active_model,
                        latency_ms,
                    )
                    return reply
            except Exception as gen_exc:
                err_l = str(gen_exc).lower()
                is_rate_limit = any(k in err_l for k in ("429", "quota", "resource_exhausted", "resourceexhausted"))
                is_model_transient = is_rate_limit or any(
                    k in err_l for k in ("503", "504", "deadline", "timeout", "unavailable", "404", "not_found")
                )

                if is_rate_limit:
                    self._pool.report_rate_limit(self._api_key, cooldown_seconds=60.0)
                    next_key_entry = self._pool.get_key()
                    if next_key_entry and next_key_entry.key != self._api_key:
                        self._api_key = next_key_entry.key
                        self._client = self._create_genai_client(self._api_key)
                        logger.info(
                            "[BUJJI LLM] Auto-rotated to another healthy API key from pool"
                        )

                logger.warning(
                    "[BUJJI LLM] provider=gemini model=%s generate_content error: %s",
                    active_model,
                    self._safe_error(gen_exc),
                )
                if is_model_transient and attempt + 1 < attempts:
                    last_error = gen_exc
                    continue

            # 2. Fallback path: interactions.create with a strict 4.0s timeout to prevent 503 retry hanging
            try:
                interaction = self._client.interactions.create(
                    model=active_model,
                    input=input_text,
                    system_instruction=system_text or self._system_prompt,
                    timeout=4.0,
                    generation_config={
                        "thinking_level": self._map_thinking_level(
                            self._reasoning_effort
                        )
                    },
                )
                reply = (interaction.output_text or "").strip()
                if reply:
                    latency_ms = (time.time() - started) * 1000
                    logger.info(
                        "[BUJJI LLM] provider=gemini model=%s latency_ms=%.0f success=True (interactions)",
                        active_model,
                        latency_ms,
                    )
                    return reply
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "[BUJJI LLM] provider=gemini model=%s attempt=%d/%d interactions fallback failed: %s",
                    active_model,
                    attempt + 1,
                    attempts,
                    self._safe_error(exc),
                )

            if attempt + 1 < attempts:
                time.sleep(0.5 * (2 ** attempt))

        logger.error(
            "[BUJJI LLM] provider=gemini failed after retries: %s",
            self._safe_error(last_error) if last_error else "unknown_error",
        )

        return USER_FALLBACK_REPLY

    def stream_generate(
        self,
        user_message: str,
        *,
        history: Optional[List[dict]] = None,
        extra_context: str = "",
        detected_language: str = "en",
        cancel_event=None,
        _override_system: Optional[str] = None,
    ):
        """Stream text deltas from Gemini (`generate_content_stream`) for low-TTFT replies."""
        if not self._api_key and self._client is None:
            return
        messages = build_chat_messages(
            user_message,
            system_prompt=self._system_prompt,
            history=history,
            extra_context=extra_context,
            detected_language=detected_language,
            override_system=_override_system,
        )
        system_text = ""
        user_and_history = []
        for msg in messages:
            role = msg.get("role")
            content = msg.get("content", "")
            if role == "system":
                system_text += str(content)
            elif role == "user":
                user_and_history.append(f"User: {content}")
            elif role == "assistant":
                user_and_history.append(f"Bujji: {content}")
            else:
                user_and_history.append(f"{role}: {content}")
        input_text = "\n\n".join(user_and_history).strip() or user_message
        cfg_kwargs = dict(system_instruction=system_text or self._system_prompt)
        afc_cls = getattr(types, "AutomaticFunctionCallingConfig", None)
        if afc_cls is not None:
            try:
                cfg_kwargs["automatic_function_calling"] = afc_cls(disable=True)
            except Exception:
                pass
        config = types.GenerateContentConfig(**cfg_kwargs)
        stream_fn = getattr(self._client.models, "generate_content_stream", None)
        if not callable(stream_fn):
            full = self.generate(
                user_message=user_message,
                history=history,
                extra_context=extra_context,
                detected_language=detected_language,
                _override_system=_override_system,
            )
            if full and (cancel_event is None or not cancel_event.is_set()):
                yield full
            return

        candidate_models = [self.model]
        for alt in ("gemini-flash-lite-latest", "gemini-3.5-flash-lite"):
            if alt not in candidate_models:
                candidate_models.append(alt)

        started = time.time()
        first_seen = False
        last_exc: Optional[Exception] = None
        for cur_model in candidate_models:
            if cancel_event is not None and cancel_event.is_set():
                return
            try:
                for chunk in stream_fn(model=cur_model, contents=input_text, config=config):
                    if cancel_event is not None and cancel_event.is_set():
                        return
                    delta = getattr(chunk, "text", None) or ""
                    if delta:
                        if not first_seen:
                            first_seen = True
                            self._pool.report_success(self._api_key)
                            logger.info(
                                "[BUJJI LLM] provider=gemini model=%s first_token_ms=%.0f (stream)",
                                cur_model,
                                (time.time() - started) * 1000.0,
                            )
                        yield delta
                if first_seen:
                    return
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "[BUJJI LLM] stream_generate model=%s failed: %s",
                    cur_model,
                    self._safe_error(exc),
                )
                if first_seen:
                    return
        if last_exc is not None:
            raise last_exc

    @staticmethod
    def _map_thinking_level(reasoning_effort: str) -> str:
        """
        Map Bujji's old reasoning terminology to Gemini's
        thinking-level terminology.
        """
        value = (reasoning_effort or "").lower()

        if value in {"max", "xhigh", "high"}:
            return "high"

        if value == "medium":
            return "medium"

        return "low"

    @staticmethod
    def _safe_error(exc: Optional[Exception]) -> str:
        if exc is None:
            return "unknown_error"

        text = str(exc)

        if len(text) > 300:
            text = text[:300] + "..."

        return f"{type(exc).__name__}: {text}"
