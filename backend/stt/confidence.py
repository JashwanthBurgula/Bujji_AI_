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
import re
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


_DESTRUCTIVE_RE = re.compile(
    r"\b(?:delete|remove|erase|format|wipe|shutdown|shut\s+down|restart|reboot|kill|"
    r"terminate|email|pay|buy|book|transfer)\b",
    re.IGNORECASE,
)

_COMMS_RE = re.compile(
    r"\b(?:send|message|text|whatsapp|call|pampu)\b",
    re.IGNORECASE,
)

_KNOWN_SAFE_CMD_RE = re.compile(
    r"^(?:open|launch|what\s+time|what'?s\s+the\s+time|time\b|tell\s+me\s+a\s+joke|"
    r"tell\s+me\s+(?:five|three|\d+)\s+facts|battery|volume|brightness|mute|unmute|pause|resume)",
    re.IGNORECASE,
)

_CONFIRM_REPLY_TOKENS = frozenset({
    "yes", "yeah", "yep", "yup", "ok", "okay", "sure", "confirm", "affirmative",
    "do it", "go ahead", "proceed", "no", "nope", "cancel", "stop", "abort",
    "avunu", "kaadu", "raddhu", "aapu", "sare",
})

_CLEAR_MSG_CMD_RE = re.compile(
    r"\b(?:send|text|message|whatsapp|call)\b.*\b(?:to|on\s+whatsapp|in\s+whatsapp)\b",
    re.IGNORECASE,
)

_SAFE_KNOWN_DIRECT_CONF = 0.55
_RESCUE_CONFIRM_CONF = 0.45


def is_destructive_action(text: str) -> bool:
    """True when an utterance triggers an external, irreversible, or destructive action.

    High-impact actions (delete/format/shutdown/pay/email) ALWAYS require confirmation.
    Comms actions (WhatsApp/message/call) respect BUJJI_CONFIRM_COMMS (default true).
    """
    t = text or ""
    if _DESTRUCTIVE_RE.search(t):
        return True
    confirm_comms = os.environ.get("BUJJI_CONFIRM_COMMS", "true").strip().lower() in {
        "1", "true", "yes", "on"
    }
    return bool(confirm_comms and _COMMS_RE.search(t))


def is_direct_comms_allowed(text: str) -> bool:
    """True only when operator explicitly sets BUJJI_CONFIRM_COMMS=false for non-destructive comms."""
    t = text or ""
    if _DESTRUCTIVE_RE.search(t):
        return False
    confirm_comms = os.environ.get("BUJJI_CONFIRM_COMMS", "true").strip().lower() in {
        "1", "true", "yes", "on"
    }
    return (not confirm_comms) and bool(_COMMS_RE.search(t))


def is_known_safe_command(text: str) -> bool:
    """True for clear, safe, non-destructive commands (open YouTube, joke, time, media)."""
    t = (text or "").strip()
    return bool(t and _KNOWN_SAFE_CMD_RE.match(t) and not is_destructive_action(t))


def is_confirmation_reply(text: str) -> bool:
    """True for short yes/no/cancel replies valid when a confirmation is pending."""
    cleaned = re.sub(r"[.,!?;:]+", "", (text or "").strip().lower())
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned in _CONFIRM_REPLY_TOKENS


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
    has_pending_confirmation: bool = False,
    min_threshold: Optional[float] = None,
    high_threshold: Optional[float] = None,
) -> ConfidenceDecision:
    """Classify an STT result into ACT, ECHO_CONFIRM, ANSWER, or ASK_REPEAT and log it.

    Policy:
      - Pending confirmation short reply ("yes"/"no"/"cancel") bypasses <0.55 ASK_REPEAT -> ACT
      - conf < min_threshold (0.55) -> ASK_REPEAT (never sent to LLM)
      - clear known safe commands (open YouTube, tell me a joke, time) at conf >= 0.55 -> ACT
      - destructive/high-impact actions in [min, high) OR unknown actions < 0.65 -> ECHO_CONFIRM
      - chat in [min, high) -> ANSWER
      - conf >= high_threshold (0.75) -> ACT
    """
    env_low, env_high = get_confidence_thresholds()
    low = env_low if min_threshold is None else min_threshold
    high = env_high if high_threshold is None else high_threshold
    conf = 0.0 if confidence is None else max(0.0, min(1.0, float(confidence)))
    lang = "te" if (language or "").lower().startswith("te") else "en"
    clean_text = (text or "").strip()
    destructive = is_destructive_action(clean_text)
    safe_known = is_known_safe_command(clean_text)

    if has_pending_confirmation and is_confirmation_reply(clean_text):
        decision = ConfidenceDecision(
            tier=ConfidenceTier.ACT,
            confidence=conf,
            is_action=False,
            language=lang,
            should_call_llm=False,
            spoken_prompt=None,
            reason=f"pending_confirmation_reply conf={conf:.2f}",
        )
    elif _RESCUE_CONFIRM_CONF <= conf < low and _CLEAR_MSG_CMD_RE.search(clean_text):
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
            reason=f"rescued_msg_cmd conf={conf:.2f} in [{_RESCUE_CONFIRM_CONF:.2f}, {low:.2f})",
        )
    elif conf < low:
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
    elif (safe_known or is_direct_comms_allowed(clean_text)) and conf >= _SAFE_KNOWN_DIRECT_CONF:
        decision = ConfidenceDecision(
            tier=ConfidenceTier.ACT,
            confidence=conf,
            is_action=is_action,
            language=lang,
            should_call_llm=True,
            spoken_prompt=None,
            reason=(
                f"safe_known conf={conf:.2f} >= {_SAFE_KNOWN_DIRECT_CONF:.2f}"
                if safe_known
                else f"direct_comms_allowed conf={conf:.2f} >= {_SAFE_KNOWN_DIRECT_CONF:.2f}"
            ),
        )
    elif conf < high:
        if is_action and (destructive or conf < 0.65):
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
                reason=f"action conf={conf:.2f} destructive={destructive}",
            )
        elif is_action:
            decision = ConfidenceDecision(
                tier=ConfidenceTier.ACT,
                confidence=conf,
                is_action=True,
                language=lang,
                should_call_llm=True,
                spoken_prompt=None,
                reason=f"non_destructive action conf={conf:.2f} >= 0.65",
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
