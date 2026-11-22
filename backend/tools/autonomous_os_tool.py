"""
tools/autonomous_os_tool.py -- ToolRouter entry point for Autonomous OS & Terminal Control.

Bridges ReActPlannerAgent with ToolRouter:
- Analyzes high-level OS, terminal, file, and system management requests.
- Handles Ring 2 confirmation loop (saving pending action for confirmation).
- Supports seamless "Try again" / "Retry" of previous actions.
- Returns Mother Voice spoken responses directly for TTSManager.
"""
from __future__ import annotations

import logging
import re
from typing import Optional

from brain.planner_agent import planner_agent

logger = logging.getLogger("bujji.tools.autonomous_os")

AUTONOMOUS_OS_KEYWORDS = [
    # Retry previous failed or stopped action
    r"^(?:try\s+again|retry|do\s+it\s+again|run\s+(?:it\s+)?again|one\s+more\s+time|malli\s+cheyyi|malli\s+try\s+cheyyi)\b",
    # Running tests / pytest / scripts / commands / backend tasks
    r"\b(?:run|execute|start)\b.*\b(?:tests?|pytest|script|command|terminal|powershell|backend)\b",
    # Process killing / termination (status queries go straight to fast local system_info!)
    r"\b(?:kill|terminate|end|stop|close|force\s+close)\b.*\b(?:process|task|app|window|program)\b",
    # Organizing / cleaning up folders
    r"\b(?:organi[sz]e|clean\s*up|sort)\b.*\b(?:downloads?|desktop|folder|files?|directory)\b",
    # Searching & finding files (PDFs, docs, images, logs, etc.)
    r"\b(?:search|find|locate|list)\b.*\b(?:files?|documents?|pdfs?|images?|logs?)\b",
    # Reading / inspecting / displaying file contents
    r"\b(?:read|inspect|display|cat|show)\s+(?:the\s+|my\s+|this\s+)?(?:contents?\s+of\s+)?(?:file|log|script|document)\b",
    r"\b(?:read|inspect|display)\b.*\b(?:file|log|contents?)\b",
    # Summarizing files or folders
    r"\b(?:summari[sz]e|summary\s+of)\b.*\b(?:folder|directory|file|project|document|code|script)\b",
    # Explicit terminal queries
    r"\b(?:in\s+the\s+)?(?:terminal|powershell|cmd|command\s+prompt)\b",
    r"\bwhat\s+(?:files|folders)\s+(?:are\s+in|do\s+i\s+have)\b",
    r"\bcheck\s+(?:the\s+)?(?:disk\s+space|free\s+space)\b",
]

_CONFIRM_KEYWORDS = re.compile(
    r"^(?:yes|proceed|confirm|do\s+it|go\s+ahead|sure|ok|okay)\b",
    re.IGNORECASE,
)

_RETRY_KEYWORDS = re.compile(
    r"^(?:try\s+again|retry|do\s+it\s+again|run\s+(?:it\s+)?again|one\s+more\s+time|malli\s+cheyyi|malli\s+try\s+cheyyi)\b",
    re.IGNORECASE,
)

# Pending confirmation state holder for session
_pending_confirmation: Optional[str] = None
# Last executed goal holder for retry functionality
_last_goal: Optional[str] = None


def get_last_goal() -> Optional[str]:
    """Returns the last executed goal in this session."""
    return _last_goal


def set_last_goal(goal: Optional[str]) -> None:
    """Sets or clears the last executed goal (useful for tests)."""
    global _last_goal
    _last_goal = goal


def autonomous_os_handler(user_text: str) -> Optional[str]:
    """
    Handles autonomous OS and terminal requests.
    Returns spoken string for TTS, or None if the utterance does not match.
    """
    global _pending_confirmation, _last_goal
    text = (user_text or "").strip()
    if not text:
        return None

    # 1. Check for confirmation of pending action
    if _pending_confirmation and _CONFIRM_KEYWORDS.search(text):
        pending_goal = _pending_confirmation
        _pending_confirmation = None
        _last_goal = pending_goal
        logger.info("[AutonomousOS] User confirmed pending goal: %r", pending_goal)
        res = planner_agent.execute_goal(pending_goal, confirmed=True)
        return res.spoken_summary

    # Fast local disk-space lookup without invoking multi-step Gemini planner
    if re.search(r"^\s*(?:check|show|get|how\s+much)\s+(?:the\s+|my\s+)?(?:disk\s+space|free\s+space)\b", text, re.I):
        from tools.system_tools import system_info_tool
        return system_info_tool(text)

    # 2. Check for retry of previous goal
    if _RETRY_KEYWORDS.search(text):
        if _last_goal:
            logger.info("[AutonomousOS] User requested retry of last goal: %r", _last_goal)
            res = planner_agent.execute_goal(_last_goal, confirmed=False)
            if res.requires_confirmation:
                _pending_confirmation = _last_goal
                return res.spoken_summary
            return f"Retrying for you now, Sir. {res.spoken_summary}"
        return "There is no recent task to retry, Sir. What would you like me to do?"

    # Let fast local action_engine handle simple deterministic app/window closes cleanly
    if re.search(r"^\s*(?:please\s+|can\s+you\s+)?close\s+(?:the\s+|my\s+|this\s+|the\s+current\s+)?[\w\s\.\+\-]+?(?:\s+(?:app|window))?\s*$", text, re.I) and not re.search(r"\b(?:process|pid|task|force)\b", text, re.I):
        return None

    # 3. Check if text matches autonomous OS keywords
    matched = False
    for pattern in AUTONOMOUS_OS_KEYWORDS:
        if re.search(pattern, text, re.IGNORECASE):
            matched = True
            break

    if not matched:
        return None

    logger.info("[AutonomousOS] Matched autonomous OS request: %r", text)
    _last_goal = text
    res = planner_agent.execute_goal(text, confirmed=False)

    if res.requires_confirmation:
        _pending_confirmation = text
        logger.info("[AutonomousOS] Stored pending confirmation for: %r", text)
        return res.spoken_summary

    return res.spoken_summary
