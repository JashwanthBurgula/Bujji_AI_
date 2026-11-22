"""
agents/laptop_control_agent.py -- Master Laptop OS, Keyboard, Cursor & Visual Control Agent.

Provides total hands-free control of Windows:
1. Semantic Visual & OS Element Clicking & Navigation:
   - "Bujji click on Biriyani"
   - "Click close button" / "Move cursor to close button"
   - "Click search" / "Click submit"
2. Universal Typing (Anywhere on the screen):
   - "Type How are you" -> Types immediately into whatever app or board is active (Antigravity, Chrome, Notepad, VS Code).
   - "Open Notepad and type 'Meeting Notes'" -> Launches app and types.
3. Coordinate Mouse & Keyboard Shortcuts:
   - "Move cursor to 500 400"
   - "Click at 100 200"
   - "Double click" / "Right click"
   - "Press Enter" / "Press Escape" / "Press Tab"
   - "Scroll down" / "Scroll up"
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, Dict, Optional, Tuple

from agents.base import AgentResult, BaseAgent
from computer.windows_agent import windows_agent
from computer import vision_click

logger = logging.getLogger("bujji.agents.laptop_control")

# ── Intent Patterns ───────────────────────────────────────────────────────────

# 1. Open app and type: "open <app> and (type|write|enter) <text>"
_OPEN_AND_TYPE_RE = re.compile(
    r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:open|launch|start)\s+(?:the\s+|my\s+|an?\s+)?(?P<app>[\w\s\-\.\+]+?)\s+and\s+(?:type|write|enter|paste|dictate)\s+[:\s]*(?P<text>.+)$",
    re.IGNORECASE,
)

# 2. Standalone type: "type <text>" or "write <text>" (types ANYWHERE)
_TYPE_ONLY_RE = re.compile(
    r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:type|write|paste|enter)\s+(?:text\s+|words?\s+)?[:\s]*(?P<text>.+)$",
    re.IGNORECASE,
)

# 3. Move cursor to coordinate: "move cursor to <x> <y>"
_MOVE_COORD_RE = re.compile(
    r"\b(?:move\s+(?:the\s+)?(?:mouse|cursor)\s+to\s+|cursor\s+to\s+)(?P<x>\d+)[,\s]+(?P<y>\d+)\b",
    re.IGNORECASE,
)

# 4. Move cursor to named target: "move cursor to close button", "move mouse to search"
_MOVE_TARGET_RE = re.compile(
    r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?move\s+(?:the\s+)?(?:cursor|mouse)\s+to\s+(?:the\s+)?(?P<target>[a-zA-Z0-9_\s\-\.\+]+)$",
    re.IGNORECASE,
)

# 5. Click at coordinate: "click at <x> <y>"
_CLICK_COORD_RE = re.compile(
    r"\b(?:click\s+(?:at\s+)?(?P<x>\d+)[,\s]+(?P<y>\d+))\b",
    re.IGNORECASE,
)

# 6. Click on named target: "click on Biriyani", "click close button", "click search"
_CLICK_TARGET_RE = re.compile(
    r"^(?:bujji[, ]+)?(?:can\s+you\s+|please\s+)?(?:click\s+(?:on\s+|the\s+)?|single\s+click\s+(?:on\s+|the\s+)?)(?P<target>[a-zA-Z0-9_\s\-\.\+]+)$",
    re.IGNORECASE,
)

# 7. Bare click: "click", "click here", "click now"
_CLICK_BARE_RE = re.compile(r"\b(?:click\s+(?:here|now|mouse|left)?|single\s+click)\b", re.IGNORECASE)

# 8. Double click / Right click
_DOUBLE_CLICK_RE = re.compile(r"\b(?:double\s*click)(?:\s+(?:on\s+|the\s+)?(?P<target>.+))?\b", re.IGNORECASE)
_RIGHT_CLICK_RE = re.compile(r"\b(?:right\s*click)(?:\s+(?:on\s+|the\s+)?(?P<target>.+))?\b", re.IGNORECASE)

# 9. Scroll: "scroll (up|down|top|bottom)"
_SCROLL_RE = re.compile(r"\b(?:scroll\s+(?P<dir>up|down|top|bottom))\b", re.IGNORECASE)

# 10. Press key / hotkey: "press enter", "press ctrl c"
_KEY_PRESS_RE = re.compile(
    r"\b(?:press|hit)\s+(?:the\s+)?(?P<key>enter|return|esc|escape|tab|space|backspace|up|down|left|right|delete)\b",
    re.IGNORECASE,
)


class LaptopControlAgent(BaseAgent):
    """Controls the mouse, keyboard, windows, and apps across the entire laptop."""

    def __init__(self):
        super().__init__(name="laptop_control", role="Master Laptop OS, Keyboard, Cursor & Visual Control Agent", priority=39)

    def can_handle(self, utterance: str, context: Optional[Dict[str, Any]] = None) -> float:
        raw = utterance.strip().lower()

        if _OPEN_AND_TYPE_RE.search(raw):
            return 0.98
        if _CLICK_TARGET_RE.search(raw) and not any(k in raw for k in ("what is", "tell me about")):
            return 0.96
        if _MOVE_TARGET_RE.search(raw):
            return 0.96
        if _MOVE_COORD_RE.search(raw):
            return 0.95
        if _CLICK_COORD_RE.search(raw):
            return 0.95
        if _DOUBLE_CLICK_RE.search(raw) or _RIGHT_CLICK_RE.search(raw):
            return 0.94
        if _CLICK_BARE_RE.search(raw):
            return 0.93
        if _SCROLL_RE.search(raw):
            return 0.92
        if _TYPE_ONLY_RE.search(raw) and not any(k in raw for k in ("what type of", "type of")):
            return 0.92
        if _KEY_PRESS_RE.search(raw):
            return 0.90

        return 0.0

    def execute(self, utterance: str, context: Optional[Dict[str, Any]] = None) -> AgentResult:
        raw = utterance.strip()
        logger.info("[LaptopControlAgent] Executing: %r", raw)

        # 1. Open app and type text
        m = _OPEN_AND_TYPE_RE.search(raw)
        if m:
            app = m.group("app").strip()
            text = m.group("text").strip().strip("'\"")
            ok = windows_agent.open_and_type(app_name=app, text=text, submit=False)
            return AgentResult(
                agent_name=self.name,
                success=ok,
                spoken_reply=f"Sir, I opened {app} and typed your text into it.",
                actions_taken=[f"os.open_and_type:{app}"],
                data={"app": app, "text": text},
            )

        # 2. Click at coordinate: "click at 500 400"
        m = _CLICK_COORD_RE.search(raw)
        if m:
            x, y = int(m.group("x")), int(m.group("y"))
            windows_agent.click(x=x, y=y)
            return AgentResult(
                agent_name=self.name,
                success=True,
                spoken_reply=f"Clicked at coordinates {x}, {y}, Sir.",
                actions_taken=["mouse.click_coord"],
                data={"x": x, "y": y},
            )

        # 3. Move cursor to coordinate: "move cursor to 500 400"
        m = _MOVE_COORD_RE.search(raw)
        if m:
            x, y = int(m.group("x")), int(m.group("y"))
            windows_agent.move_cursor(x, y, smooth=True)
            return AgentResult(
                agent_name=self.name,
                success=True,
                spoken_reply=f"Moved the cursor to coordinates {x}, {y}, Sir.",
                actions_taken=[f"mouse.move:{x},{y}"],
                data={"x": x, "y": y},
            )

        # 4. Click on named target: "click on Biriyani", "click close button"
        m = _CLICK_TARGET_RE.search(raw)
        if m:
            target = m.group("target").strip()
            # If target is pure numbers, route to coordinate click
            coord_m = re.match(r"^(\d+)[,\s]+(\d+)$", target)
            if coord_m:
                x, y = int(coord_m.group(1)), int(coord_m.group(2))
                windows_agent.click(x=x, y=y)
                return AgentResult(
                    agent_name=self.name,
                    success=True,
                    spoken_reply=f"Clicked at coordinates {x}, {y}, Sir.",
                    actions_taken=["mouse.click_coord"],
                    data={"x": x, "y": y},
                )

            # Locate element visually or via UIA and click
            success, coords, msg = vision_click.locate_and_act(target, action="click")
            return AgentResult(
                agent_name=self.name,
                success=success,
                spoken_reply=msg,
                actions_taken=[f"vision.click:{target}"],
                data={"target": target, "coords": coords},
            )

        # 5. Move cursor to named target: "move cursor to close button"
        m = _MOVE_TARGET_RE.search(raw)
        if m:
            target = m.group("target").strip()
            coord_m = re.match(r"^(\d+)[,\s]+(\d+)$", target)
            if coord_m:
                x, y = int(coord_m.group(1)), int(coord_m.group(2))
                windows_agent.move_cursor(x, y, smooth=True)
                return AgentResult(
                    agent_name=self.name,
                    success=True,
                    spoken_reply=f"Moved the cursor to coordinates {x}, {y}, Sir.",
                    actions_taken=["mouse.move_coord"],
                    data={"x": x, "y": y},
                )

            success, coords, msg = vision_click.locate_and_act(target, action="move")
            return AgentResult(
                agent_name=self.name,
                success=success,
                spoken_reply=msg,
                actions_taken=[f"vision.move_cursor:{target}"],
                data={"target": target, "coords": coords},
            )

        # 5. Standalone typing (ANYWHERE on the screen)
        m = _TYPE_ONLY_RE.search(raw)
        if m:
            text = m.group("text").strip().strip("'\"")
            windows_agent.type_text_anywhere(text)
            return AgentResult(
                agent_name=self.name,
                success=True,
                spoken_reply=f"Typed it for you, Sir.",
                actions_taken=["os.type_text_anywhere"],
                data={"text": text},
            )

        # 6. Double click (with target or bare)
        m = _DOUBLE_CLICK_RE.search(raw)
        if m and m.group("target"):
            target = m.group("target").strip()
            success, coords, msg = vision_click.locate_and_act(target, action="double_click")
            return AgentResult(
                agent_name=self.name,
                success=success,
                spoken_reply=msg,
                actions_taken=[f"vision.double_click:{target}"],
            )
        elif _DOUBLE_CLICK_RE.search(raw):
            windows_agent.double_click()
            return AgentResult(
                agent_name=self.name,
                success=True,
                spoken_reply="Double-clicked, Sir.",
                actions_taken=["mouse.double_click"],
            )

        # 7. Right click (with target or bare)
        m = _RIGHT_CLICK_RE.search(raw)
        if m and m.group("target"):
            target = m.group("target").strip()
            success, coords, msg = vision_click.locate_and_act(target, action="right_click")
            return AgentResult(
                agent_name=self.name,
                success=success,
                spoken_reply=msg,
                actions_taken=[f"vision.right_click:{target}"],
            )
        elif _RIGHT_CLICK_RE.search(raw):
            windows_agent.right_click()
            return AgentResult(
                agent_name=self.name,
                success=True,
                spoken_reply="Right-clicked, Sir.",
                actions_taken=["mouse.right_click"],
            )

        # 8. Bare click: "click", "click here"
        if _CLICK_BARE_RE.search(raw):
            windows_agent.click()
            return AgentResult(
                agent_name=self.name,
                success=True,
                spoken_reply="Clicked, Sir.",
                actions_taken=["mouse.click"],
            )

        # 10. Scroll
        m = _SCROLL_RE.search(raw)
        if m:
            direction = m.group("dir").lower()
            from actions.system_actions import scroll_screen
            res = scroll_screen(direction)
            return AgentResult(
                agent_name=self.name,
                success=res.success,
                spoken_reply=f"Scrolled {direction}, Sir.",
                actions_taken=[f"mouse.scroll:{direction}"],
            )

        # 11. Press key
        m = _KEY_PRESS_RE.search(raw)
        if m:
            key = m.group("key").lower()
            windows_agent.press_key(key)
            return AgentResult(
                agent_name=self.name,
                success=True,
                spoken_reply=f"Pressed {key}, Sir.",
                actions_taken=[f"keyboard.press:{key}"],
            )

        return AgentResult(
            agent_name=self.name,
            success=False,
            spoken_reply="Sir, I couldn't interpret that laptop control action.",
            error="UNKNOWN_CONTROL_ACTION",
        )
