"""Live Presentation Mode tool wired into ToolRouter (active-window-guarded!).

Returns None instantly unless PowerPoint, Google Slides, Canva, or a PDF viewer is focused,
so normal chat, music ('next song'), and browser ('next tab') commands are never stolen.
"""

from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger("bujji.tools.presentation")

SILENT_RESULT = "[SILENT]"

PRESENTATION_KEYWORDS = [
    r"^(?:bujji[\s,]+)?(?:please\s+|can\s+you\s+)?(?:(?:start|begin|play|run|launch|open|show)\s+(?:the\s+|my\s+)?(?:presentation|slide\s*show|deck)|go\s+(?:full\s*screen|into\s+presentation(?:\s+mode)?)|present(?:\s+(?:this|the\s+deck|now))?)(?:\s+from\s+(?:the\s+)?(?:start|beginning))?(?:\s+now|\s+please)?[.!?,]*$",
    r"^(?:bujji[\s,]+)?(?:please\s+|can\s+you\s+)?(?:end|exit|close|stop|quit|leave)\s+(?:the\s+|my\s+)?(?:presentation|slide\s*show|full\s*screen)(?:\s+now|\s+please)?[.!?,]*$",
    r"^(?:bujji[\s,]+)?(?:please\s+|can\s+you\s+)?(?:(?:go\s+to\s+|move\s+to\s+|show\s+|flip\s+to\s+|change\s+to\s+)?(?:the\s+)?next(?:\s+(?:slide|one|page))?|(?:move|go|step)\s+forward|forward|advance(?:\s+(?:the\s+)?slide)?|next\s+please|mundhuku)(?:\s+please)?[.!?,]*$",
    r"^(?:bujji[\s,]+)?(?:please\s+|can\s+you\s+)?(?:(?:go\s+to\s+|move\s+to\s+|show\s+|flip\s+to\s+|change\s+to\s+|return\s+to\s+)?(?:the\s+)?prev(?:ious)?(?:\s+(?:slide|one|page))?|(?:the\s+)?(?:prior|earlier|last)\s+(?:slide|one|page)|(?:go|move|step|slide)\s+back(?:\s+(?:one|a\s+slide|slide))?|back(?:\s+(?:slide|one|a\s+slide))?|venakki)(?:\s+please)?[.!?,]*$",
    r"^(?:bujji[\s,]+)?(?:please\s+|can\s+you\s+)?(?:(?:go\s+to\s+)?(?:the\s+)?(?:first|final)\s+slide|go\s+to\s+(?:the\s+)?(?:start|beginning|end))(?:\s+please)?[.!?,]*$",
]


def presentation_tool_handler(user_text: str) -> Optional[str]:
    """Handle slideshow voice commands SILENTLY when a presentation deck is the active window."""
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
        # Silent execution on success: never talk over the speaker during a live presentation!
        if out.verified:
            return SILENT_RESULT
        return out.summary if out.summary else None
    except Exception as exc:
        logger.debug("[PresentationTool] Skipped cleanly: %s", exc)
        return None
