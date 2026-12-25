"""
stt/confidence.py -- Three-tier STT confidence policy for P1.6 (Ears).

Tiers:
  - conf >= high_threshold (default 0.75) -> ACT (execute command / answer directly)
  - min_threshold <= conf < high_threshold (0.55..0.75):
      * actions -> ECHO_CONFIRM (echo back and confirm before executing)
      * chat    -> ANSWER (safe conversational reply)
  - conf < min_threshold (default 0.55) -> ASK_REPEAT (bilingual EN/TE, NEVER sent to LLM as fact)

Every decision is returned as a Pydantic v2 ConfidenceDecision and logged with task_id.
"""

from __future__ import annotations

import logging
import os
from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger("bujji.stt.confidence")


class ConfidenceTier(str, Enum):
    ACT = "act"
    ECHO_CONFIRM = "echo_confirm"
    ANSWER = "answer"
    ASK_REPEAT = "ask_repeat"


class ConfidenceDecision(BaseModel):
    """Typed result of evaluating STT transcript confidence."""

    model_config = ConfigDict(frozen=True)

    tier: ConfidenceTier
    confidence: float = Field(ge=0.0, le=1.0)
    is_action: bool
    language: str = "en"
    should_call_llm: bool
    spoken_prompt: Optional[str] = None
    reason: str = ""


def _read_float_env(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(0.0, min(1.0, float(raw)))
    except ValueError:
        return default


def get_confidence_thresholds() -> tuple[float, float]:
    """Return (min_threshold, high_threshold) from env with safe defaults (0.55, 0.75)."""
    low = _read_float_env("BUJJI_STT_MIN_CONFIDENCE", 0.55)
    high = _read_float_env("BUJJI_STT_HIGH_CONFIDENCE", 0.75)
    if high < low:
        high = low
    return low, high


def evaluate_confidence(
    confidence: Optional[float],
    text: str,
    *,
    language: str = "en",
    is_action: bool = False,
    task_id: str = "",
    min_threshold: Optional[float] = None,
    high_threshold: Optional[float] = None,
) -> ConfidenceDecision:
    """Classify an STT result into ACT, ECHO_CONFIRM, ANSWER, or ASK_REPEAT and log it."""
    env_low, env_high = get_confidence_thresholds()
    low = env_low if min_threshold is None else min_threshold
    high = env_high if high_threshold is None else high_threshold
    conf = 0.0 if confidence is None else max(0.0, min(1.0, float(confidence)))
    lang = "te" if (language or "").lower().startswith("te") else "en"
    clean_text = (text or "").strip()

    if conf < low:
        prompt = (
            "Sarigga vinapadaledu. Malli cheppandi."
            if lang == "te"
            else "I didn't catch that clearly. Could you please repeat?"
        )
        decision = ConfidenceDecision(
            tier=ConfidenceTier.ASK_REPEAT,
            confidence=conf,
            is_action=is_action,
            language=lang,
            should_call_llm=False,
            spoken_prompt=prompt,
            reason=f"conf={conf:.2f} < min={low:.2f}",
        )
    elif conf < high:
        if is_action:
            prompt = (
                f"Meeru '{clean_text}' annara? Confirm cheyandi."
                if lang == "te"
                else f"Did you say {clean_text}? Please confirm."
            )
            decision = ConfidenceDecision(
                tier=ConfidenceTier.ECHO_CONFIRM,
                confidence=conf,
                is_action=True,
                language=lang,
                should_call_llm=False,
                spoken_prompt=prompt,
                reason=f"action conf={conf:.2f} in [{low:.2f}, {high:.2f})",
            )
        else:
            decision = ConfidenceDecision(
                tier=ConfidenceTier.ANSWER,
                confidence=conf,
                is_action=False,
                language=lang,
                should_call_llm=True,
                spoken_prompt=None,
                reason=f"chat conf={conf:.2f} in [{low:.2f}, {high:.2f})",
            )
    else:
        decision = ConfidenceDecision(
            tier=ConfidenceTier.ACT,
            confidence=conf,
            is_action=is_action,
            language=lang,
            should_call_llm=True,
            spoken_prompt=None,
            reason=f"conf={conf:.2f} >= high={high:.2f}",
        )

    logger.info(
        "stt_confidence_gate task_id=%s tier=%s conf=%.2f is_action=%s lang=%s call_llm=%s reason=%s",
        task_id or "turn",
        decision.tier.value,
        decision.confidence,
        decision.is_action,
        decision.language,
        decision.should_call_llm,
        decision.reason,
    )
    return decision
