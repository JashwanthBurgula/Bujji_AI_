"""
LLM runtime configuration for Bujji.

Gemini is the primary provider.
Ollama remains available as a local provider.
Experiential configuration is retained temporarily for migration rollback.
"""

from __future__ import annotations

import os
import pathlib
from dataclasses import dataclass
from dotenv import load_dotenv

# Ensure backend/.env and root .env are both loaded regardless of working directory
_backend_dir = pathlib.Path(__file__).resolve().parent.parent
_backend_env = _backend_dir / ".env"
_root_env = _backend_dir.parent / ".env"
if _backend_env.is_file():
    load_dotenv(_backend_env)
if _root_env.is_file():
    load_dotenv(_root_env)
load_dotenv()


DEFAULT_PROVIDER = "gemini"
DEFAULT_MODEL = os.environ.get("GEMINI_MODEL") or os.environ.get("LLM_MODEL") or "gemini-3.5-flash-lite"
DEFAULT_BASE_URL = ""
DEFAULT_TIMEOUT_S = 25.0
DEFAULT_MAX_RETRIES = 2
DEFAULT_REASONING_EFFORT = "low"


@dataclass(frozen=True)
class LLMRuntimeConfig:
    provider: str
    model: str
    base_url: str
    api_key: str
    timeout_s: float
    max_retries: int
    reasoning_effort: str
    ollama_host: str
    num_ctx: int
    num_thread: int

    @property
    def has_api_key(self) -> bool:
        return bool(self.api_key)


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def load_llm_config(
    model_override: str | None = None,
    num_ctx: int = 2048,
    num_thread: int = 4,
) -> LLMRuntimeConfig:

    provider = (_env("LLM_PROVIDER") or DEFAULT_PROVIDER).lower()

    # Normalize provider aliases.
    if provider in ("google", "google-gemini"):
        provider = "gemini"

    if provider in ("explabs", "astra", "gpt-6-astra"):
        provider = "experiential"

    # Determine model.
    if model_override and not (provider == "gemini" and "qwen" in model_override.lower()):
        model = model_override.strip()
    else:
        model = _env("LLM_MODEL") or _env("MODEL_NAME")

        if not model:
            if provider == "ollama":
                model = _env("OLLAMA_MODEL") or "qwen2.5:7b"
            elif provider == "gemini":
                model = (
                    _env("BUJJI_GEMINI_PRIMARY_MODEL")
                    or "gemini-3.1-flash-lite"
                )
            else:
                model = DEFAULT_MODEL

    # Timeout.
    timeout_raw = _env("EXPLABS_TIMEOUT_S") or str(DEFAULT_TIMEOUT_S)

    try:
        timeout_s = float(timeout_raw)
    except ValueError:
        timeout_s = DEFAULT_TIMEOUT_S

    # Retry count.
    retries_raw = _env("EXPLABS_MAX_RETRIES") or str(DEFAULT_MAX_RETRIES)

    try:
        max_retries = int(retries_raw)
    except ValueError:
        max_retries = DEFAULT_MAX_RETRIES

    max_retries = max(0, min(max_retries, 4))

    # Reasoning level.
    effort = (
        _env("EXPLABS_REASONING_EFFORT")
        or DEFAULT_REASONING_EFFORT
    ).lower()

    if effort not in ("low", "medium", "high", "xhigh", "max"):
        effort = DEFAULT_REASONING_EFFORT

    # Provider-specific API key.
    if provider == "gemini":
        api_key = _env("GEMINI_API_KEY")
    else:
        api_key = _env("EXPLABS_API_KEY")

    # Provider-specific base URL.
    if provider == "gemini":
        base_url = ""
    else:
        base_url = (
            _env("EXPLABS_BASE_URL")
            or "https://api.experientiallabs.ai/v1"
        ).rstrip("/")

    return LLMRuntimeConfig(
        provider=provider,
        model=model,
        base_url=base_url,
        api_key=api_key,
        timeout_s=timeout_s,
        max_retries=max_retries,
        reasoning_effort=effort,
        ollama_host=_env("OLLAMA_HOST") or "http://localhost:11434",
        num_ctx=int(
            os.environ.get("BUJJI_NUM_CTX", str(num_ctx))
        ),
        num_thread=num_thread,
    )