"""
voice/compound_splitter.py -- Split compound spoken commands into (action_part, question_part).

Guarantees that conversational/question text (e.g., "tell me a joke", "what is the time")
is NEVER passed to app or browser launchers. Supports English and common connectors:
  - "open YouTube and tell me a joke" -> ("open YouTube", "tell me a joke")
  - "open Chrome and ask what is Python" -> ("open Chrome", "what is Python")
  - "launch Spotify, then give me five facts about Hyderabad" -> ("launch Spotify", "give me five facts about Hyderabad")
"""

from __future__ import annotations

import re
from typing import Optional

from pydantic import BaseModel, ConfigDict

_ACTION_HEAD_RE = re.compile(
    r"^(?:(?:hey\s+|hi\s+)?bujji[\s,]+)?(?:please\s+|can\s+you\s+)?"
    r"(?:open|launch|start|close|mute|unmute|turn\s+(?:on|off)|set\s+volume|set\s+brightness|take\s+a\s+screenshot)\b",
    re.IGNORECASE,
)

_COMPOUND_SPLIT_RE = re.compile(
    r"^(?P<head>.+?)(?:,?\s+(?:and\s+also|and\s+then|and|then)\s+)"
    r"(?P<tail>(?:tell\s+me|tell\s+us|ask(?:\s+me)?|what\s+is|what'?s|who\s+is|why\s+is|"
    r"how\s+(?:does|do|is|to)|give\s+me|explain|define|share|check\s+the\s+time).+)$",
    re.IGNORECASE,
)

_LEADING_ASK_RE = re.compile(r"^ask(?:\s+me)?\s+", re.IGNORECASE)


class CompoundCommand(BaseModel):
    """Structured split of a compound utterance into one tool action + one LLM/QA tail."""

    model_config = ConfigDict(frozen=True)

    action_text: str
    question_text: str


def split_compound_command(text: str) -> Optional[CompoundCommand]:
    """Return CompoundCommand(action_text, question_text) if text clearly combines action + QA."""
    raw = (text or "").strip()
    if not raw:
        return None

    m = _COMPOUND_SPLIT_RE.match(raw)
    if not m:
        return None

    head = m.group("head").strip(" ,.")
    tail = m.group("tail").strip(" ,.")
    if not head or not tail:
        return None
    if not _ACTION_HEAD_RE.match(head):
        return None

    # Strip leading "ask " so the LLM receives the clean question
    clean_tail = _LEADING_ASK_RE.sub("", tail).strip() or tail
    return CompoundCommand(action_text=head, question_text=clean_tail)
