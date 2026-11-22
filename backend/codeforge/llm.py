"""Minimal, dependency-free LLM adapters.

CodeForge only needs one capability: ``generate(system, user) -> str``. Keeping the
interface this small means the Bujji orchestrator can plug in any provider by
implementing a single method, exactly like the pluggable TTS manager.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from .errors import ConfigError, LLMError

log = logging.getLogger(__name__)

_RETRY_STATUS = frozenset({429, 500, 502, 503, 504})


class LLMClient(Protocol):
    """Anything that can turn a system + user prompt into text."""

    def generate(self, system: str, user: str) -> str: ...


def _post_json(
    url: str,
    payload: dict[str, Any],
    headers: Mapping[str, str],
    timeout_s: float,
    *,
    retries: int = 2,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """POST JSON and return the decoded JSON body, retrying transient failures."""
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise ConfigError(f"Model API URL must be http or https, got {url!r}")
    body = json.dumps(payload).encode("utf-8")
    request_headers = {"Content-Type": "application/json", **headers}
    last_error: Exception | None = None

    for attempt in range(retries + 1):
        request = urllib.request.Request(  # noqa: S310 - scheme validated above
            url, data=body, headers=request_headers, method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout_s) as response:  # noqa: S310
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            last_error = LLMError(f"HTTP {exc.code} from model API: {detail}")
            if exc.code not in _RETRY_STATUS:
                raise last_error from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            last_error = LLMError(f"Could not reach model API: {exc}")
        except json.JSONDecodeError as exc:
            raise LLMError("Model API returned invalid JSON") from exc

        if attempt < retries:
            delay = 2**attempt
            log.warning("Model API call failed (%s); retrying in %ss", last_error, delay)
            sleep(delay)

    assert last_error is not None
    raise last_error


class GeminiClient:
    """Google Gemini via the public REST API (API key sent in a header, not the URL)."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.1-flash-lite",
        *,
        temperature: float = 0.2,
        timeout_s: float = 120.0,
    ) -> None:
        if not api_key:
            raise ConfigError("GEMINI_API_KEY is required for GeminiClient")
        self._api_key = api_key
        self._model = model
        self._temperature = temperature
        self._timeout_s = timeout_s

    def generate(self, system: str, user: str) -> str:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self._model}:generateContent"
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": self._temperature},
        }
        data = _post_json(url, payload, {"x-goog-api-key": self._api_key}, self._timeout_s)
        try:
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(part.get("text", "") for part in parts)
        except (KeyError, IndexError, TypeError) as exc:
            reason = data.get("promptFeedback") or data.get("error") or "no candidates"
            raise LLMError(f"Gemini returned no usable text ({reason})") from exc
        if not text.strip():
            raise LLMError("Gemini returned an empty response")
        return text


class OllamaClient:
    """Local models through Ollama's ``/api/chat`` endpoint."""

    def __init__(
        self,
        model: str = "qwen2.5-coder:7b",
        base_url: str = "http://localhost:11434",
        *,
        temperature: float = 0.2,
        timeout_s: float = 300.0,
    ) -> None:
        self._model = model
        self._base_url = base_url.rstrip("/")
        self._temperature = temperature
        self._timeout_s = timeout_s

    def generate(self, system: str, user: str) -> str:
        payload = {
            "model": self._model,
            "stream": False,
            "options": {"temperature": self._temperature},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        data = _post_json(f"{self._base_url}/api/chat", payload, {}, self._timeout_s)
        try:
            text = data["message"]["content"]
        except (KeyError, TypeError) as exc:
            raise LLMError("Ollama response had no message content") from exc
        if not text.strip():
            raise LLMError("Ollama returned an empty response")
        return text


def llm_from_env(environ: Mapping[str, str] | None = None) -> LLMClient:
    """Pick a backend from ``BUJJI_LLM`` (``gemini`` default, or ``ollama``)."""
    import os

    env = os.environ if environ is None else environ
    backend = env.get("BUJJI_LLM", "gemini").lower()
    if backend == "gemini":
        return GeminiClient(
            env.get("GEMINI_API_KEY", ""),
            env.get("BUJJI_GEMINI_MODEL", "gemini-3.1-flash-lite"),
        )
    if backend == "ollama":
        return OllamaClient(
            env.get("BUJJI_OLLAMA_MODEL", "qwen2.5-coder:7b"),
            env.get("BUJJI_OLLAMA_URL", "http://localhost:11434"),
        )
    raise ConfigError(f"Unknown BUJJI_LLM backend: {backend!r} (use 'gemini' or 'ollama')")
