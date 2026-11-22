"""
tools/os_assistant.py — Registers the OS assistant (apps, music, calls, Siri-like).

One registration path for voice_loop and FastAPI so both entry points can act.
"""
from __future__ import annotations

import logging
from pathlib import Path

from tools.registry import Tool, tool_router

logger = logging.getLogger("bujji.os_assistant")

ACTION_ENGINE_KEYWORDS = [
    r"\b(?:open|launch|start|run)\s+(?:the\s+|my\s+|an?\s+)?(?!alarm\b|timer\b|reminder\b|conversation\b)\w",
    r"\b(?:close|quit|exit)\s+(?:the\s+|my\s+)?(?!conversation\b|bujji\b)\w+",
    r"\bcan\s+you\s+(?:open|close)\b",
    r"\bplease\s+(?:open|close)\b",
    r"\bbring\s+up\b",
    r"\bgo\s+to\b",
    r"\bvisit\b",
    r"\bnavigate\s+to\b",
    r"\bplay\b",
    r"\b(?:pause|resume|unpause)\b",
    r"\bput\s+on\s+(?:some\s+)?music\b",
    r"\bpause\s+(?:the\s+)?(?:music|song|track)\b",
    r"\b(?:skip|next)\s+(?:track|song)\b",
    r"\bprevious\s+(?:track|song)\b",
    r".+\s+(?:on|in)\s+(?:youtube(?:\s+music)?|spotify)\b",
    r"\bnotification",
    r"\b(?:answer|pick\s+up|attend|decline|reject)\s+(?:the\s+|my\s+)?call",
    r"\bspeak\s+on\s+(?:my\s+)?behalf\b",
    r"\btell\s+them\b",
    r"\block\s+(?:the\s+)?(?:screen|pc|computer|laptop)\b",
    r"\b(?:take\s+a\s+)?screenshot\b",
    r"\b(?:search|google)\s+(?:the\s+web\s+|youtube\s+)?(?:for\s+)?",
    r"\byoutube\s+search\b",
    r"\b(?:search|ask)\s+chat\s*gpt\b",
    r"\b(?:search|ask|query|find|look\s+up)\s+(?:on\s+|in\s+)?(?:claude(?:\s+ai)?|gemini|perplexity|github|chat\s*gpt)\b",
    r"\b(?:search|ask|query|find|look\s+up)\s+.+\s+(?:on|in|with)\s+(?:claude(?:\s+ai)?|gemini|perplexity|github|chat\s*gpt)\b",
    r"\bchat\s*gpt\b",
    r"\bunmute\b",
    r"\bmute\b",
    r"\bvolume\s+(?:up|down)\b",
    r"\bbrightness\b",
    r"\b(?:minimize|maximize)\s+(?:this\s+|the\s+|current\s+|all\s+)?(?:window|windows|app|apps|screen)\b",
    r"\bshow\s+(?:the\s+)?desktop\b",
    r"\bswitch\s+(?:to\s+\S+|window|windows|app|apps)\b",
    r"\bnext\s+window\b",
    r"\bscroll\s+(?:to\s+(?:the\s+)?)?(?:up|down|top|bottom)\b",
    r"\b(?:new|close|next|previous)\s+tab\b",
    r"\b(?:refresh|reload)\s+(?:the\s+|this\s+)?page\b",
    r"\bpress\s+(?:enter|esc|escape)\b",
    r"\bgo\s+back\b",
    r"^(?:please\s+|can\s+you\s+)?(?:type|dictate|enter\s+text)\s+\S",
]


def ensure_action_engine(store=None) -> None:
    """
    Register (or replace) action_engine on the global tool_router.
    Safe to call more than once. Voice loop should pass the live ReminderStore.
    """
    from tools.action_tool import make_action_handler
    from memory.reminders import ReminderStore

    if store is None:
        store = _default_store()

    tool_router._tools = [t for t in tool_router._tools if t.name != "action_engine"]
    tool_router.register(Tool(
        name="action_engine",
        description=(
            "Device assistant: open apps/sites, play music, read notifications, "
            "help with calls, lock screen, volume, screenshot, web search."
        ),
        keywords=ACTION_ENGINE_KEYWORDS,
        handler=make_action_handler(store),
        priority=25,
    ))
    logger.info("OS assistant registered on tool_router")


def _default_store():
    from memory.reminders import ReminderStore
    import os
    from paths import MEMORY_DB
    db = Path(os.environ.get("BUJJI_MEMORY_DB") or str(MEMORY_DB))
    db.parent.mkdir(parents=True, exist_ok=True)
    return ReminderStore(user_id=os.environ.get("BUJJI_DEFAULT_USER", "default"), db_path=db)
