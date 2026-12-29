"""Context-aware Presentation Mode parser & active-app detector (PowerPoint / Slides / PDF)."""

from __future__ import annotations

import re
from enum import Enum
from typing import Optional

from kernel.perception.window import ActiveWindowInfo

_PRESENTATION_PROCS = frozenset({
    "powerpnt.exe",
    "soffice.bin",
    "acrobat.exe",
    "acrord32.exe",
    "sumatrapdf.exe",
    "foxitpdfreader.exe",
})

_PRESENTATION_TITLE_MARKERS = (
    "powerpoint",
    "slide show",
    "slideshow",
    "google slides",
    "canva",
    "pitch",
    "keynote",
    ".pptx",
    ".ppt",
    ".pdf",
)


class PresentationAction(str, Enum):
    START_SLIDESHOW = "start_slideshow"
    NEXT_SLIDE = "next_slide"
    PREV_SLIDE = "prev_slide"
    EXIT_SLIDESHOW = "exit_slideshow"
    FIRST_SLIDE = "first_slide"
    LAST_SLIDE = "last_slide"


_START_RE = re.compile(
    r"^(?:bujji[\s,]+)?(?:start|begin|play|run|open)\s+(?:the\s+|my\s+)?(?:presentation|slide\s*show|ppt)(?:\s+now|\s+please)?[.!?,]*$",
    re.IGNORECASE,
)
_EXIT_RE = re.compile(
    r"^(?:bujji[\s,]+)?(?:end|exit|close|stop)\s+(?:the\s+|my\s+)?(?:presentation|slide\s*show)[.!?,]*$",
    re.IGNORECASE,
)
_NEXT_RE = re.compile(
    r"^(?:bujji[\s,]+)?(?:next(?:\s+slide)?|forward|go\s+forward|advance(?:\s+slide)?|move\s+(?:to\s+)?next(?:\s+slide)?|mundhuku)[.!?,]*$",
    re.IGNORECASE,
)
_PREV_RE = re.compile(
    r"^(?:bujji[\s,]+)?(?:prev(?:ious)?(?:\s+slide)?|back|go\s+back|last\s+slide\s+please|venakki)[.!?,]*$",
    re.IGNORECASE,
)
_FIRST_RE = re.compile(
    r"^(?:bujji[\s,]+)?(?:first\s+slide|go\s+to\s+(?:the\s+)?(?:start|beginning|first\s+slide))[.!?,]*$",
    re.IGNORECASE,
)
_LAST_RE = re.compile(
    r"^(?:bujji[\s,]+)?(?:last\s+slide|final\s+slide|go\s+to\s+(?:the\s+)?end)[.!?,]*$",
    re.IGNORECASE,
)


def detect_presentation_app(win: ActiveWindowInfo) -> Optional[str]:
    """Return friendly presentation app label if foreground window is a deck/slideshow/PDF."""
    proc = (win.process_name or "").strip().lower()
    title = (win.window_title or "").strip().lower()
    if proc == "powerpnt.exe" or "powerpoint" in title or ".pptx" in title or ".ppt" in title:
        return "powerpoint"
    if "google slides" in title:
        return "google_slides"
    if "canva" in title:
        return "canva"
    if proc in _PRESENTATION_PROCS or any(m in title for m in _PRESENTATION_TITLE_MARKERS):
        return "presentation"
    return None


def parse_presentation_command(text: str) -> Optional[PresentationAction]:
    """Parse concise voice commands for slideshow control."""
    cleaned = (text or "").strip()
    if not cleaned:
        return None
    if _START_RE.match(cleaned):
        return PresentationAction.START_SLIDESHOW
    if _EXIT_RE.match(cleaned):
        return PresentationAction.EXIT_SLIDESHOW
    if _FIRST_RE.match(cleaned):
        return PresentationAction.FIRST_SLIDE
    if _LAST_RE.match(cleaned):
        return PresentationAction.LAST_SLIDE
    if _NEXT_RE.match(cleaned):
        return PresentationAction.NEXT_SLIDE
    if _PREV_RE.match(cleaned):
        return PresentationAction.PREV_SLIDE
    return None


def key_for_presentation_action(action: PresentationAction) -> str:
    """Map PresentationAction to standard key name for keyboard dispatch."""
    return {
        PresentationAction.START_SLIDESHOW: "f5",
        PresentationAction.NEXT_SLIDE: "right",
        PresentationAction.PREV_SLIDE: "left",
        PresentationAction.EXIT_SLIDESHOW: "esc",
        PresentationAction.FIRST_SLIDE: "home",
        PresentationAction.LAST_SLIDE: "end",
    }[action]
