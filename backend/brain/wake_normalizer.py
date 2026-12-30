"""
brain/wake_normalizer.py -- Shared wake-word & ASR phonetic normalization helpers.

Single source of truth reused by ToolRouter, IntentEngine, FuzzyCommandResolver,
and calls/intent_parser so wake-word stripping and phonetic ASR repair
('Buzzy' -> 'Bujji') behave identically everywhere without duplicating regexes.
"""
from __future__ import annotations

import re

# Common Indian-English / Whisper phonetic slips for "Bujji"
WAKE_ASR_ALIASES = (
    "bujji",
    "buzzy",
    "buji",
    "boogie",
    "buggy",
    "budgie",
    "bujee",
    "bogie",
    "boogy",
    "bujjii",
    "bujjy",
)
_WAKE_ALT = "|".join(WAKE_ASR_ALIASES)

# Command / question tokens that confirm a leading wake word is a vocative
_COMMAND_NEXT_TOKENS = (
    r"(?:open|launch|start|close|shut\s+down|quit|kill|stop|play|pause|resume|"
    r"next|prev|previous|send|message|msg|text|ping|tell|call|ring|dial|make|place|"
    r"whatsapp|check|show|get|list|what|who|how|when|where|which|why|"
    r"set|remind|wake|take|lock|mute|unmute|volume|brightness|"
    r"calculate|compute|search|google|youtube|find|locate|"
    r"create|write|code|generate|delete|remove|fix|analy[sz]e|explain|define|"
    r"turn|read|copy|paste|run|execute|clean|organi[sz]e|can\s+you|please|could\s+you|"
    r"iam|i'm|i\s+am|im|feeling|feel|order|book|type|click|move|cursor|scroll|press|"
    r"double\s+click|right\s+click|drag|today|news|current\s+affairs|weather|yes|no|sure|yeah)"
)

_LEADING_VOCATIVE_PUNCT_RE = re.compile(
    rf"^(?:(?:hey|hi|ok|okay)\s+)?(?:{_WAKE_ALT})\s*[,:;]+\s*",
    re.IGNORECASE,
)

_LEADING_VOCATIVE_CMD_RE = re.compile(
    rf"^(?:(?:hey|hi|ok|okay)\s+)?(?:{_WAKE_ALT})\s+(?={_COMMAND_NEXT_TOKENS}\b)",
    re.IGNORECASE,
)

_LEADING_WAKE_REWRITE_RE = re.compile(
    rf"^(?P<prefix>(?:hey|hi|ok|okay)\s+)?(?P<wake>{_WAKE_ALT})(?=\s*[,:;]|\s+{_COMMAND_NEXT_TOKENS}\b)",
    re.IGNORECASE,
)

# Recipient context: "... to buzzy" / "call buzzy" / "message boogie" -> "... Bujji"
_TARGET_WAKE_ALIAS_RE = re.compile(
    r"\b(?P<prep>to|for|call|calling|ring|dial|message|msg|text|ping|tell|with)\s+"
    r"(?P<alias>buzzy|buji|boogie|buggy|budgie|bujee|bogie|boogy|bujjii|bujjy)\b",
    re.IGNORECASE,
)


def canonicalize_asr_text(text: str) -> str:
    """
    Normalize common ASR phonetic slips ('Buzzy' -> 'Bujji', 'whatsap' -> 'WhatsApp',
    'tic-tac to' -> 'tic-tac-toe', ChatGPT variants) before intent parsing/routing.
    """
    clean = (text or "").strip()
    if not clean:
        return ""

    # Leading wake word ("Buzzy send ..." -> "Bujji send ...")
    clean = _LEADING_WAKE_REWRITE_RE.sub(
        lambda m: f"{m.group('prefix') or ''}Bujji",
        clean,
        count=1,
    )

    # Target recipient ("to buzzy" -> "to Bujji")
    clean = _TARGET_WAKE_ALIAS_RE.sub(
        lambda m: f"{m.group('prep')} Bujji",
        clean,
    )

    # Phonetic repair: Whisper mishearing "I am hungry" as "I am Hendrik" or "I am Hendri"
    clean = re.sub(
        r"\b(?:i(?:'m|\s+am|\s*am)\s+)(?:hendrik|hendri)\b",
        "I am hungry",
        clean,
        flags=re.IGNORECASE,
    )
    # Phonetic repair: Whisper mishearing "ByteSentinel" as "Bujji sentinel" / "bite sentinel" / "byte central"
    clean = re.sub(
        r"\b(?:bujji|buji|buzzy|bite|byte|bright)\s+sentinel\b|\bbyte\s+central\b",
        "ByteSentinel",
        clean,
        flags=re.IGNORECASE,
    )

    # Phonetic name repair: Whisper transcribing "I am Jashwanth" as "I am just short", "I am jaswant", "I am jashwant"
    clean = re.sub(
        r"\b(?:i(?:'m|\s+am|\s*am)\s+|my\s+name\s+is\s+)(?:just\s+short|jaswant|jashwant|jaswanth|jashwath)\b",
        "I am Jashwanth",
        clean,
        flags=re.IGNORECASE,
    )

    # Common product / game transcription slips
    clean = re.sub(
        r"\b(?:chagivity|cha\s*givity|chat\s*gvt|chatsypt|chat\s*gpt|chatgpt|chat-gpt|chat\s*gbt|chad\s*gpt|charge\s*pt|chargept|chat\s*jpt|chat\s*gpd|chat\s*tv|chat\s*g\.?\s*p\.?\s*t\.?)\b",
        "ChatGPT",
        clean,
        flags=re.IGNORECASE,
    )
    # Claude / Claude AI (strictly context-guarded so 'cloud computing' / 'google cloud' remain untouched)
    clean = re.sub(r"\bcloud\s+a\.?\s*i\.?\b", "Claude AI", clean, flags=re.IGNORECASE)
    clean = re.sub(
        r"\b(open|launch|start|close|quit|exit|ask|prompt)\s+(?:the\s+|my\s+)?cloud\b"
        r"(?!\s*(?:computing|storage|drive|platform|gaming|server|sync|backup|console|9|nine|flare)\b)",
        r"\1 Claude",
        clean,
        flags=re.IGNORECASE,
    )
    clean = re.sub(
        r"\b(search|ask|query)\s+(?:on\s+|in\s+)?cloud\s+(?=(?:on|for|about|to)\b)",
        r"\1 Claude ",
        clean,
        flags=re.IGNORECASE,
    )
    # GitHub slips in app/site launch or search context ("Open Get Application", "Open Get Hub")
    clean = re.sub(
        r"\b(open|launch|start|go\s+to|visit|browse|search)\s+(?:the\s+|my\s+)?(?:get\s+application|git\s+application|get\s+app)\b",
        r"\1 GitHub",
        clean,
        flags=re.IGNORECASE,
    )
    clean = re.sub(r"\b(?:get\s*hub|git\s*hub)\b", "GitHub", clean, flags=re.IGNORECASE)
    clean = re.sub(r"\b(?:gemeni|geminy|jimini|jemini)\b", "Gemini", clean, flags=re.IGNORECASE)
    clean = re.sub(r"\banti[\s\-]+gravity\b", "Antigravity", clean, flags=re.IGNORECASE)
    clean = re.sub(r"\bwhat'?s\s*app\b|\bwhatsap+\b|\bvatsap+\b", "WhatsApp", clean, flags=re.IGNORECASE)
    clean = re.sub(r"\byoutub\b|\byou\s+tube\b", "YouTube", clean, flags=re.IGNORECASE)
    clean = re.sub(r"\btic[\s\-]*tac[\s\-]*(?:to|two|too)\b", "tic-tac-toe", clean, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", clean).strip()


def is_wake_only_utterance(text: str) -> bool:
    """Return True when the utterance is just the wake word with no command."""
    if not text:
        return False
    stripped = re.sub(r"[^\w\s]", "", text.lower()).strip()
    norm = re.sub(r"[^\w\s]", "", canonicalize_asr_text(stripped).lower()).strip()
    wake_only_tokens = {
        "bujji", "buji", "bugi", "buzzy", "boogie", "booji", "bogie", "pudgy",
        "hey bujji", "ok bujji", "okay bujji", "hi bujji", "hello bujji",
        "hey buzzy", "ok buzzy",
    }
    return norm in wake_only_tokens or stripped in wake_only_tokens


def strip_wake_vocative(text: str) -> str:
    """
    Strip leading wake-word vocative ('Bujji, ...', 'Hey Buzzy send ...')
    while preserving target uses ('call Bujji', 'message Bujji', 'send hello to Bujji').
    """
    raw = canonicalize_asr_text(text)
    if not raw:
        return ""

    stripped = _LEADING_VOCATIVE_PUNCT_RE.sub("", raw, count=1).strip()
    if stripped != raw and stripped:
        return stripped

    stripped = _LEADING_VOCATIVE_CMD_RE.sub("", raw, count=1).strip()
    return stripped or raw
