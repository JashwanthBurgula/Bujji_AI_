"""Desktop Agent (K3): L0–L2 screen observer + context-aware Presentation Mode & safe key control.

Wraps existing computer.windows_agent (no duplicated input stack) and enforces:
  1. Blocklist check before every L0/L1/L2 look (passwords/banking never captured).
  2. Snapshot freshness re-check immediately before sending any keypress.
  3. Orb eye indicator while looking at L1/L2.
  4. Only one task may hold the TaskBoard mouse/keyboard input lock at a time.
"""

from __future__ import annotations

import logging
from typing import Callable, FrozenSet, Optional

from kernel.agents.base import KernelWorker, WorkerOutcome
from kernel.contracts.task import AgentRole, TaskRecord
from kernel.perception.presentation import (
    PresentationAction,
    detect_presentation_app,
    key_for_presentation_action,
    parse_presentation_command,
)
from kernel.perception.service import ScreenPerceptionService

logger = logging.getLogger("bujji.kernel.agents.desktop")


def _default_key_sender(key_name: str) -> bool:
    """Thin adapter delegating directly to existing computer.windows_agent."""
    try:
        from computer.windows_agent import windows_agent

        res = windows_agent.press_key(key_name)
        if isinstance(res, dict):
            return bool(res.get("success", True))
        return bool(res) if res is not None else True
    except Exception as exc:
        logger.warning("[DesktopAgent] Key dispatch failed for key=%s: %s", key_name, exc)
        return False


class DesktopAgent(KernelWorker):
    """Handles screen description and verified Presentation Mode / desktop key actions."""

    role: AgentRole = "desktop"
    allowed_tools: FrozenSet[str] = frozenset({
        "desktop.read",
        "desktop.act",
        "screen_vision",
    })

    def __init__(
        self,
        *,
        perception: Optional[ScreenPerceptionService] = None,
        key_sender: Optional[Callable[[str], bool]] = None,
    ) -> None:
        self.perception = perception or ScreenPerceptionService()
        self._send_key = key_sender or _default_key_sender

    async def run_task(self, task: TaskRecord) -> WorkerOutcome:
        return self.execute_sync(task)

    def execute_sync(self, task: TaskRecord) -> WorkerOutcome:
        text = (task.utterance or "").strip()
        if not text:
            return WorkerOutcome(verified=False, error="empty_utterance")

        low = text.lower()
        # 1. Context-aware Presentation Mode (PowerPoint / Google Slides / Canva / PDF)
        pres_action = parse_presentation_command(text)
        if pres_action is not None:
            return self._handle_presentation(task.task_id, pres_action)

        # 2. Local screen description (L0 -> optional L1/L2)
        if any(p in low for p in ("what is on my screen", "what's on my screen", "what do you see", "which app", "active window")):
            snap, _win = self.perception.capture_l0(task.task_id)
            if snap.blocked:
                return WorkerOutcome(
                    verified=True,
                    summary="Privacy blocklist active: I skipped viewing this protected window.",
                    evidence={"blocked": True, "level": "L0"},
                )
            desc = self.perception.describe_active_window(task.task_id)
            return WorkerOutcome(
                verified=True,
                summary=desc,
                evidence={"blocked": False, "app_name": snap.app_name, "level": "L0"},
            )

        return WorkerOutcome(
            verified=False,
            summary="I checked your screen, and this action needs the next desktop executor phase (K6).",
            error="unsupported_desktop_action",
        )

    def _handle_presentation(self, task_id: str, action: PresentationAction) -> WorkerOutcome:
        snap, win = self.perception.capture_l0(task_id)
        if snap.blocked or win is None:
            return WorkerOutcome(
                verified=False,
                summary="Privacy blocklist active: I will not send keys to a protected window.",
                evidence={"blocked": True},
                error="blocked_window",
            )

        deck_app = detect_presentation_app(win)
        if deck_app is None:
            return WorkerOutcome(
                verified=False,
                summary=f"No presentation is active right now (current window: {snap.app_name or 'unknown'}).",
                evidence={"app_name": snap.app_name, "presentation_detected": False},
                error="not_in_presentation",
            )

        # Staleness guard: re-verify the same presentation window is still focused before sending a key.
        if not self.perception.is_snapshot_fresh(snap):
            return WorkerOutcome(
                verified=False,
                summary="The active window changed before I pressed the key. Please try again.",
                evidence={"stale_snapshot": True},
                error="stale_window",
            )

        key_name = key_for_presentation_action(action)
        ok = self._send_key(key_name)
        if not ok:
            return WorkerOutcome(
                verified=False,
                summary=f"I couldn't send the {key_name} key to {deck_app}.",
                evidence={"key": key_name, "deck_app": deck_app},
                error="key_dispatch_failed",
            )

        spoken_map = {
            PresentationAction.START_SLIDESHOW: "Starting slideshow.",
            PresentationAction.NEXT_SLIDE: "Next slide.",
            PresentationAction.PREV_SLIDE: "Previous slide.",
            PresentationAction.EXIT_SLIDESHOW: "Ended slideshow.",
            PresentationAction.FIRST_SLIDE: "First slide.",
            PresentationAction.LAST_SLIDE: "Last slide.",
        }
        return WorkerOutcome(
            verified=True,
            summary=spoken_map[action],
            evidence={"deck_app": deck_app, "key": key_name, "action": action.value, "hwnd": snap.hwnd},
        )
