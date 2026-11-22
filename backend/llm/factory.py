"""Create the active Bujji LLM provider."""

from __future__ import annotations

import logging
from typing import Optional

from llm.config import LLMRuntimeConfig, load_llm_config
from llm.prompts import build_system_prompt

logger = logging.getLogger(__name__)


def create_llm(
    model: Optional[str] = None,
    num_ctx: int = 2048,
    num_thread: int = 4,
    system_prompt: Optional[str] = None,
    config: Optional[LLMRuntimeConfig] = None,
):
    """
    Return the configured Bujji LLM provider.

    Supported providers:
        gemini -> GeminiLLM
        ollama -> OllamaLLM
        experiential -> ExperientialLLM (temporary legacy fallback)
    """

    cfg = config or load_llm_config(
        model_override=model,
        num_ctx=num_ctx,
        num_thread=num_thread,
    )

    prompt = system_prompt or build_system_prompt()

    # ---------------------------------------------------------
    # Ollama
    # ---------------------------------------------------------
    if cfg.provider == "ollama":
        from llm.ollama_llm import OllamaLLM

        logger.info(
            "[BUJJI LLM] creating provider=ollama model=%s host=%s",
            cfg.model,
            cfg.ollama_host,
        )

        return OllamaLLM(
            model=cfg.model,
            host=cfg.ollama_host,
            system_prompt=prompt,
            num_ctx=cfg.num_ctx,
            num_thread=cfg.num_thread,
        )

    # ---------------------------------------------------------
    # Gemini
    # ---------------------------------------------------------
    if cfg.provider == "gemini":
        from llm.gemini import GeminiLLM

        logger.info(
            "[BUJJI LLM] creating provider=gemini model=%s",
            cfg.model,
        )

        return GeminiLLM(
            model=cfg.model,
            api_key=cfg.api_key,
            system_prompt=prompt,
            timeout_s=cfg.timeout_s,
            max_retries=cfg.max_retries,
            reasoning_effort=cfg.reasoning_effort,
            config=cfg,
        )

    # ---------------------------------------------------------
    # Legacy Experiential fallback
    # ---------------------------------------------------------
    from llm.experiential import ExperientialLLM

    logger.info(
        "[BUJJI LLM] creating provider=experiential model=%s base_url=%s",
        cfg.model,
        cfg.base_url,
    )

    return ExperientialLLM(
        model=cfg.model,
        api_key=cfg.api_key,
        base_url=cfg.base_url,
        system_prompt=prompt,
        timeout_s=cfg.timeout_s,
        max_retries=cfg.max_retries,
        reasoning_effort=cfg.reasoning_effort,
        config=cfg,
    )