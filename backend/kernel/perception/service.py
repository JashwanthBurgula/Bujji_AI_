"""Orchestrated L0–L2 screen perception with blocklist gating, Orb eye indicator, and staleness check."""

from __future__ import annotations

import logging
import uuid
from typing import Any, Callable, Optional

from kernel.contracts.screen import ScreenLevel, ScreenSnapshot
from kernel.perception.blocklist import BlocklistChecker
from kernel.perception.ocr import L2OCRResult, capture_window_ocr
from kernel.perception.uia import L1Snapshot, capture_l1_uia
from kernel.perception.window import ActiveWindowInfo, get_active_window_info

logger = logging.getLogger("bujji.kernel.perception.service")


class ScreenPerceptionService:
    """Privacy-first screen observer: blocklist checked BEFORE recording title or capturing pixels."""

    def __init__(
        self,
        *,
        blocklist: Optional[BlocklistChecker] = None,
        window_probe: Optional[Callable[[], ActiveWindowInfo]] = None,
        uia_probe: Optional[Callable[[Optional[int]], L1Snapshot]] = None,
        ocr_probe: Optional[Callable[[Optional[int]], L2OCRResult]] = None,
        orb: Any = None,
    ) -> None:
        self.blocklist = blocklist or BlocklistChecker()
        self._window_probe = window_probe or get_active_window_info
        self._uia_probe = uia_probe or capture_l1_uia
        self._ocr_probe = ocr_probe or capture_window_ocr
        self._orb = orb

    def _set_eye(self, active: bool, level: str = "L0", reason: str = "") -> None:
        if self._orb is not None and hasattr(self._orb, "send_eye_state"):
            try:
                self._orb.send_eye_state(active, level=level, reason=reason)
            except Exception:
                pass

    def capture_l0(self, task_id: str) -> tuple[ScreenSnapshot, Optional[ActiveWindowInfo]]:
        """Capture L0 metadata. If blocklisted, title/app are scrubbed and raw info is withheld."""
        win = self._window_probe()
        blocked, reason = self.blocklist.check(
            process_name=win.process_name,
            window_title=win.window_title,
            window_class=win.window_class,
            is_password_field=win.is_password_field,
        )
        if blocked:
            logger.info("[Perception.L0] Skipped blocklisted window (reason=%s)", reason)
            return (
                ScreenSnapshot(
                    snapshot_id=f"sn-{uuid.uuid4().hex[:10]}",
                    task_id=task_id,
                    level=ScreenLevel.L0,
                    app_name="",
                    window_title="",
                    focused_control="",
                    blocked=True,
                    left_device=False,
                    hwnd=None,
                ),
                None,
            )
        return (
            ScreenSnapshot(
                snapshot_id=f"sn-{uuid.uuid4().hex[:10]}",
                task_id=task_id,
                level=ScreenLevel.L0,
                app_name=win.app_name,
                window_title=win.window_title,
                focused_control=win.focused_control,
                blocked=False,
                left_device=False,
                hwnd=win.hwnd,
            ),
            win,
        )

    def inspect_l1(self, task_id: str) -> tuple[ScreenSnapshot, Optional[L1Snapshot]]:
        """Capture L1 UIA tree locally while displaying the Orb eye indicator."""
        snap, win = self.capture_l0(task_id)
        if snap.blocked or win is None:
            return snap, None
        self._set_eye(True, level="L1", reason=snap.app_name)
        try:
            l1 = self._uia_probe(win.hwnd)
            if l1.has_password_field:
                logger.info("[Perception.L1] Password control detected; scrubbing snapshot.")
                return (
                    ScreenSnapshot(
                        snapshot_id=snap.snapshot_id,
                        task_id=task_id,
                        level=ScreenLevel.L1,
                        blocked=True,
                        left_device=False,
                        hwnd=None,
                    ),
                    None,
                )
            return (
                ScreenSnapshot(
                    snapshot_id=snap.snapshot_id,
                    task_id=task_id,
                    level=ScreenLevel.L1,
                    app_name=snap.app_name,
                    window_title=snap.window_title,
                    blocked=False,
                    left_device=False,
                    hwnd=snap.hwnd,
                ),
                l1,
            )
        finally:
            self._set_eye(False, level="L1")

    def inspect_l2(self, task_id: str) -> tuple[ScreenSnapshot, Optional[L2OCRResult]]:
        """Capture L2 local window screenshot + OCR (never leaves laptop)."""
        snap, win = self.capture_l0(task_id)
        if snap.blocked or win is None:
            return snap, None
        self._set_eye(True, level="L2", reason=snap.app_name)
        try:
            ocr = self._ocr_probe(win.hwnd)
            return (
                ScreenSnapshot(
                    snapshot_id=snap.snapshot_id,
                    task_id=task_id,
                    level=ScreenLevel.L2,
                    app_name=snap.app_name,
                    window_title=snap.window_title,
                    blocked=False,
                    left_device=False,
                    hwnd=snap.hwnd,
                ),
                ocr,
            )
        finally:
            self._set_eye(False, level="L2")

    def is_snapshot_fresh(self, snap: ScreenSnapshot) -> bool:
        """Re-check before any click/keystroke that the active window hasn't changed or become blocked."""
        if snap.blocked or snap.hwnd is None:
            return False
        cur_snap, _cur_win = self.capture_l0(snap.task_id)
        if cur_snap.blocked or cur_snap.hwnd != snap.hwnd:
            return False
        return True

    def describe_active_window(self, task_id: str) -> str:
        """Human-friendly description of the active window (honors blocklist strictly)."""
        snap, _win = self.capture_l0(task_id)
        if snap.blocked:
            return "Privacy blocklist active: I skipped viewing this protected window."
        if not snap.app_name and not snap.window_title:
            return "I couldn't detect an active window right now."
        parts = [p for p in (snap.app_name, snap.window_title) if p]
        return "You are currently in: " + " — ".join(parts)
