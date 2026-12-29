"""Universal verified desktop control adapter (highlight + staleness check + user input pause)."""

from __future__ import annotations

from typing import Callable, Optional

from pydantic import BaseModel, ConfigDict

from kernel.perception.service import ScreenPerceptionService
from kernel.perception.uia import UIElementSummary


class TargetHighlight(BaseModel):
    model_config = ConfigDict(frozen=True)

    matched: bool
    target_query: str
    element_name: str = ""
    control_type: str = ""
    hwnd: Optional[int] = None
    reason: str = ""


class DesktopActionOutcome(BaseModel):
    model_config = ConfigDict(frozen=True)

    ok: bool
    status: str  # clicked | paused_user_input | target_not_found | stale_window | blocked_window | dispatch_failed
    highlight: Optional[TargetHighlight] = None
    message: str = ""


ClickFn = Callable[[UIElementSummary, Optional[int]], bool]


class DesktopControlAdapter:
    """Finds and verifies UI targets via L1 before any click; pauses if the user touches input."""

    def __init__(
        self,
        *,
        perception: Optional[ScreenPerceptionService] = None,
        click_fn: Optional[ClickFn] = None,
    ) -> None:
        self.perception = perception or ScreenPerceptionService()
        self._click_fn = click_fn

    def highlight_target(self, task_id: str, target_name: str) -> tuple[TargetHighlight, Optional[UIElementSummary]]:
        query = (target_name or "").strip().lower()
        if not query:
            return TargetHighlight(matched=False, target_query="", reason="empty_target"), None

        snap, l1 = self.perception.inspect_l1(task_id)
        if snap.blocked or l1 is None:
            return TargetHighlight(matched=False, target_query=target_name, reason="blocked_window"), None

        # Exact match first, then substring match across visible UIA elements
        exact = next((e for e in l1.elements if e.name.strip().lower() == query), None)
        chosen = exact or next((e for e in l1.elements if query in e.name.strip().lower()), None)
        if chosen is None:
            return (
                TargetHighlight(matched=False, target_query=target_name, hwnd=snap.hwnd, reason="target_not_found"),
                None,
            )

        return (
            TargetHighlight(
                matched=True,
                target_query=target_name,
                element_name=chosen.name,
                control_type=chosen.control_type,
                hwnd=snap.hwnd,
                reason="matched_exact" if exact is not None else "matched_substring",
            ),
            chosen,
        )

    def click_verified_target(
        self,
        task_id: str,
        target_name: str,
        *,
        user_touched_input: bool = False,
    ) -> DesktopActionOutcome:
        if user_touched_input:
            return DesktopActionOutcome(
                ok=False,
                status="paused_user_input",
                message="Paused because you moved the mouse or pressed a key.",
            )

        snap, _win = self.perception.capture_l0(task_id)
        if snap.blocked:
            return DesktopActionOutcome(
                ok=False,
                status="blocked_window",
                message="Privacy blocklist active: cannot interact with protected window.",
            )

        hl, elem = self.highlight_target(task_id, target_name)
        if not hl.matched or elem is None:
            status = "blocked_window" if hl.reason == "blocked_window" else "target_not_found"
            return DesktopActionOutcome(ok=False, status=status, highlight=hl, message=f"Target not found: {target_name}")

        # Re-check window freshness right before dispatch.
        if not self.perception.is_snapshot_fresh(snap):
            return DesktopActionOutcome(
                ok=False,
                status="stale_window",
                highlight=hl,
                message="Window changed before click; re-checking required.",
            )

        if self._click_fn is None:
            return DesktopActionOutcome(
                ok=False,
                status="dispatch_failed",
                highlight=hl,
                message="No click executor wired.",
            )

        ok = self._click_fn(elem, snap.hwnd)
        return DesktopActionOutcome(
            ok=ok,
            status="clicked" if ok else "dispatch_failed",
            highlight=hl,
            message=f"Clicked {elem.name}." if ok else f"Click failed on {elem.name}.",
        )
