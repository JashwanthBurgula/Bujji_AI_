"""Rule-based job router mapping tasks to worker roles (desktop, comms, web_schedule)."""

from __future__ import annotations

import re

from kernel.contracts.task import AgentRole

_COMMS_RE = re.compile(
    r"\b(?:email|mail|gmail|reply|whatsapp|message|text|call|dm|contact|ping|send\s+to)\b",
    re.IGNORECASE,
)
_WEB_SCHED_RE = re.compile(
    r"\b(?:calendar|meeting|schedule|remind|reminder|alarm|timer|flight|book|hotel|swiggy|zomato|search\s+the\s+web|research|buy|order|ticket)\b",
    re.IGNORECASE,
)
_DESKTOP_RE = re.compile(
    r"\b(?:screen|window|click|type|scroll|vs\s*code|vscode|code|bug|fix|test|pytest|file|folder|doc|docs|sheet|sheets|excel|word|notepad|app|browser\s+tab|cursor)\b",
    re.IGNORECASE,
)


def assign_role(utterance: str) -> AgentRole:
    """Deterministically assign one worker role without invoking an LLM."""
    text = (utterance or "").strip()
    if not text:
        return "main"
    if _COMMS_RE.search(text):
        return "comms"
    if _WEB_SCHED_RE.search(text):
        return "web_schedule"
    if _DESKTOP_RE.search(text):
        return "desktop"
    return "main"
