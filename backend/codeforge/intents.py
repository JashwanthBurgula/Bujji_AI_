"""Turn a (voice-transcribed) sentence into a CodeForge intent.

Rule-based on purpose: it is instant, free, offline and fully predictable. Speech
recognition produces noisy text ("text to speach"), so the topic is passed through
untouched and the language model interprets it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class IntentKind(Enum):
    WRITE = "write"
    RUN = "run"
    TEST = "test"
    FIX = "fix"
    SETUP = "setup"
    CONFIRM = "confirm"
    OPEN = "open"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Intent:
    kind: IntentKind
    topic: str = ""


_WAKE = re.compile(r"^\s*(?:(?:hey|ok|okay)\s+)?bujji\b[\s,:;.!-]*", re.IGNORECASE)
_POLITE = re.compile(r"^(?:please\s+|can you\s+|could you\s+|would you\s+|just\s+|now\s+)+", re.IGNORECASE)
_TARGET = r"(?:the |this |that |my |our )?"

_NOUN = r"(?:code|program|script|application|app|tool|module|project|function|class|bot|cli)"
_ADJ = r"(?:(?:professional|pro|python|production|clean|robust|simple|complete|full|new|strong)\s+)*"
_WRITE_WITH_TOPIC = re.compile(
    rf"\b(?:write|create|make|build|generate|develop|code)\b\s+(?:me\s+)?(?:a|an|the|some)?\s*"
    rf"{_ADJ}(?:{_NOUN}\s+)*{_NOUN}\b(?:\s+in\s+python)?\s*(?:on|for|about|to|that|which|of)?\s+(?P<topic>\S.*)$",
    re.IGNORECASE,
)
_WRITE_BARE = re.compile(r"\b(?:write|create|make|generate)\b.*\bcode\s*$", re.IGNORECASE)

_CONFIRM = re.compile(r"^(?:yes[ ,]*)?(?:confirm(?: install(?:ation)?)?|go ahead|proceed)$", re.IGNORECASE)
_SETUP = re.compile(
    r"\b(?:set ?up|prepare|create)\b.*\b(?:environment|env|venv)\b"
    r"|\binstall\b.*\b(?:dependencies|requirements|packages)\b",
    re.IGNORECASE,
)
_TEST = re.compile(
    rf"\b(?:test|check)\b {_TARGET}(?:code|program|script|project|it|app)\b"
    r"|\brun (?:the |all |my )?(?:tests?|test cases)\b|^test it$",
    re.IGNORECASE,
)
_RUN = re.compile(
    rf"\b(?:run|execute|start|launch)\b {_TARGET}(?:code|program|script|project|app|it|game)\b",
    re.IGNORECASE,
)
_RUN_PROJECT = re.compile(
    r"^(?:please\s+)?(?:run|execute|start|launch|play)\s+(?:the\s+|this\s+|that\s+|my\s+)?"
    r"(?:(?:code|project|program|game|script|app)\s+(?:on|of|for|about)\s+)?"
    r"(?P<topic>[\w\s-]+?)"
    r"(?:\s+(?:code|project|program|game|script|app))?"
    r"(?:\s+(?:so\s+that\s+i\s+can\s+see\s+(?:the\s+)?output|to\s+see\s+(?:the\s+)?output|output))?$",
    re.IGNORECASE,
)
_FIX = re.compile(
    rf"\b(?:fix|repair|debug)\b (?:{_TARGET}(?:code|error|bug|problem|program|script|project)|it)\b",
    re.IGNORECASE,
)
_OPEN = re.compile(
    rf"\bopen\b\s+{_TARGET}(?:(?:codeforge|generated|latest|last)\s+)?(?:project|codeforge|editor)\b"
    rf"|\bopen\s+{_TARGET}(?:project|code|it)\s+in\s+(?:vs\s*code|vscode|visual\s+studio\s+code|editor)\b",
    re.IGNORECASE,
)
_TRAILING_LANG = re.compile(r"\s+in\s+python\s*$", re.IGNORECASE)


def _normalise(utterance: str) -> str:
    text = _WAKE.sub("", utterance.strip(), count=1)
    text = _POLITE.sub("", text.strip())
    text = re.sub(r"\s+", " ", text).strip(" \t.!?,;:")
    return text


def parse_intent(utterance: str) -> Intent:
    """Classify ``utterance``. Order matters: explicit writing beats everything else."""
    text = _normalise(utterance)
    if not text:
        return Intent(IntentKind.UNKNOWN)

    if _CONFIRM.match(text):
        return Intent(IntentKind.CONFIRM)
    if match := _WRITE_WITH_TOPIC.search(text):
        topic = _TRAILING_LANG.sub("", match["topic"]).strip(" .,!?")
        return Intent(IntentKind.WRITE, topic)
    if _WRITE_BARE.search(text):
        return Intent(IntentKind.WRITE)
    if _SETUP.search(text):
        return Intent(IntentKind.SETUP)
    if _TEST.search(text):
        return Intent(IntentKind.TEST)
    if match := _RUN_PROJECT.match(text):
        t = (match.group("topic") or "").strip().lower()
        if t in ("it", "code", "the code", "program", "script", "project", "game", "app", "output", "the output"):
            t = ""
        return Intent(IntentKind.RUN, t)
    if _RUN.search(text):
        return Intent(IntentKind.RUN)
    if _FIX.search(text):
        return Intent(IntentKind.FIX)
    if _OPEN.search(text):
        return Intent(IntentKind.OPEN)
    return Intent(IntentKind.UNKNOWN)
