"""
calls/intent_parser.py -- Dedicated call intent parser for Bujji.

Extracts structured calling intent:
  {
      "action": "call",
      "call_type": "voice" | "video",
      "target": str,
  }

Distinguishes:
  - "voice call", "audio call", "call" -> voice
  - "video call", "video"              -> video
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

# Dedicated regex patterns for call requests
_WHATSAPP_CALL_PATTERNS = [
    # 1. "make/place a (voice/video/audio) call to <target> (with/on/via whatsapp)"
    re.compile(
        r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:make|start|place|give|do)\s+(?:a\s+|an\s+)?(?P<type>voice|video|audio)?\s*call\s+(?:to\s+)?(?P<target>.+?)(?:\s+(?:with|on|via|in|through)\s+whatsapp)?$",
        re.I,
    ),
    # 2. "(voice/video/audio) call (to) <target> (with/on/via whatsapp)"
    re.compile(
        r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?P<type>voice|video|audio)?\s*call\s+(?:to\s+)?(?P<target>.+?)(?:\s+(?:with|on|via|in|through)\s+whatsapp)?$",
        re.I,
    ),
    # 3. "call <target> (on/with/via whatsapp) (voice/video/audio)"
    re.compile(
        r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?call\s+(?:to\s+)?(?P<target>.+?)\s+(?:with|on|via|in|through)\s+whatsapp(?:\s+(?P<type>voice|video|audio))?$",
        re.I,
    ),
    # 4. "whatsapp (voice/video/audio) call (to) <target>"
    re.compile(
        r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?whatsapp\s+(?P<type>voice|video|audio)?\s*call\s+(?:to\s+)?(?P<target>.+?)$",
        re.I,
    ),
    # 5. "start a (voice/video) call with <target> (on whatsapp)"
    re.compile(
        r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:start|initiate|open)\s+(?:a\s+)?(?P<type>voice|video|audio)?\s*call\s+(?:with\s+)?(?P<target>.+?)(?:\s+(?:with|on|via|in|through)\s+whatsapp)?$",
        re.I,
    ),
]


def clean_call_target(raw_target: str) -> str:
    """Cleans conversational fillers, titles, and channel keywords from target name."""
    t = (raw_target or "").strip()
    # Strip trailing punctuation
    t = t.rstrip(".?!,")
    # Strip trailing politeness fillers
    t = re.sub(r"\s+(?:for\s+me|please|now|right\s+now|quickly)$", "", t, flags=re.I).strip()
    # Strip channel mentions if captured inside target
    t = re.sub(r"\s+(?:with|on|via|in|through)\s+whatsapp.*$", "", t, flags=re.I).strip()
    # Strip call type words if trailing
    t = re.sub(r"\s+(?:voice|video|audio)(?:\s+call)?$", "", t, flags=re.I).strip()
    # Strip leading polite words
    t = re.sub(r"^(?:my\s+)?(?:friend|best\s+friend|bro|brother|sis|sister|contact)\s+", "", t, flags=re.I).strip()
    return t


def parse_call_intent(text: str) -> Optional[Dict[str, Any]]:
    """
    Parses utterance into structured call intent.
    Returns:
      {"action": "call", "call_type": "voice" | "video", "target": str}
      or None if utterance does not match calling intent.
    """
    raw = (text or "").strip()
    if not raw:
        return None

    # Normalize ASR wake-word slips and "open WhatsApp and ..." prefixes via shared helper
    from brain.wake_normalizer import strip_wake_vocative
    norm = strip_wake_vocative(raw)
    norm = re.sub(
        r"^(?:can\s+you\s+|please\s+)?(?:open|launch|start|go\s+to)\s+whatsapp\s+(?:and\s+)?",
        "",
        norm,
        flags=re.I,
    ).strip() or raw

    # Fast keyword check: must contain "call" or "ring"
    if not re.search(r"\b(?:call(?:ed|ing)?|ring)\b", norm, re.I):
        return None

    for candidate in (norm, raw):
        for pattern in _WHATSAPP_CALL_PATTERNS:
            m = pattern.match(candidate)
            if m:
                raw_type = (m.group("type") or "").strip().lower()
                call_type = "video" if "video" in raw_type else "voice"

                raw_target = (m.group("target") or "").strip()
                target = clean_call_target(raw_target)

                if target:
                    return {
                        "action": "call",
                        "call_type": call_type,
                        "target": target,
                        "raw_utterance": raw,
                    }

    # Fallback pattern: anything starting with "call/ring <target>"
    m_simple = re.match(r"^(?:bujji[, ]+)?(?:please\s+)?(?:call|ring)\s+(?P<target>.+?)(?:\s+(?:on|with|via)\s+whatsapp)?$", norm, re.I)
    if m_simple:
        target = clean_call_target(m_simple.group("target"))
        if target:
            return {
                "action": "call",
                "call_type": "voice",
                "target": target,
                "raw_utterance": raw,
            }

    return None
