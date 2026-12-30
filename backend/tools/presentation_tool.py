"""Live Presentation Mode tool wired into ToolRouter (active-window-guarded!).

Returns None instantly unless PowerPoint, Google Slides, Canva, or a PDF viewer is focused,
so normal chat, music ('next song'), and browser ('next tab') commands are never stolen.
"""

from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger("bujji.tools.presentation")

PRESENTATION_KEYWORDS = [
    r"^(?:bujji[\s,]+)?(?:start|begin|play|run|open)\s+(?:the\s+|my\s+)?(?:presentation|slide\s*show)(?:\s+now|\s+please)?[.!?,]*$",
    r"^(?:bujji[\s,]+)?(?:end|exit|close|stop)\s+(?:the\s+|my\s+)?(?:presentation|slide\s*show)[.!?,]*$",
    r"^(?:bujji[\s,]+)?(?:next(?:\s+slide)?|forward|go\s+forward|advance(?:\s+slide)?|move\s+(?:to\s+)?next(?:\s+slide)?|mundhuku)[.!?,]*$",
    r"^(?:bujji[\s,]+)?(?:prev(?:ious)?(?:\s+slide)?|back|go\s+back|venakki)[.!?,]*$",
    r"^(?:bujji[\s,]+)?(?:first\s+slide|last\s+slide|final\s+slide)[.!?,]*$",
]


def presentation_tool_handler(user_text: str) -> Optional[str]:
    """Handle slideshow voice commands ONLY when a presentation deck is the active window."""
    text = (user_text or "").strip()
    if not text:
        return None
    try:
        from kernel.agents.desktop import DesktopAgent
        from kernel.contracts.task import TaskRecord
        from kernel.perception.presentation import parse_presentation_command

        if parse_presentation_command(text) is None:
            return None

        agent = DesktopAgent()
        out = agent.execute_sync(TaskRecord(task_id="live-pres", utterance=text, owner_role="desktop"))
        if out.error in ("not_in_presentation", "blocked_window"):
            return None
        return out.summary if out.summary else None
    except Exception as exc:
        logger.debug("[PresentationTool] Skipped cleanly: %s", exc)
        return None
