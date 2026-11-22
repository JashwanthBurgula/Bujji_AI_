"""
calls/verifier.py -- State Machine & Verification Engine for WhatsApp Calling.

State Machine:
  LAUNCHED -> CHAT_READY -> BUTTON_FOUND -> CALL_SCREEN -> RINGING | FAILED

Provides structured transition logging, timeout-governed condition polling,
and verification against live UIA markers.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from calls.driver_interface import CallVerifierState
from calls.whatsapp_config import (
    CALL_SCREEN_ACTIVE_MARKERS,
    CALL_SCREEN_TIMEOUT,
    POLL_INTERVAL,
)

logger = logging.getLogger("bujji.calls.verifier")


class CallVerifier:
    """State machine governing call lifecycle and post-condition verification."""

    def __init__(self, contact_name: str, call_type: str = "voice"):
        self.contact_name = contact_name
        self.call_type = call_type
        self.current_state = CallVerifierState.IDLE
        self.start_time = time.time()
        self.history: List[Tuple[CallVerifierState, float, str]] = []
        self._record_transition(CallVerifierState.IDLE, "Verifier initialized")

    def _elapsed(self) -> float:
        return time.time() - self.start_time

    def _record_transition(self, new_state: CallVerifierState, reason: str = ""):
        old_state = self.current_state
        self.current_state = new_state
        elapsed = self._elapsed()
        self.history.append((new_state, elapsed, reason))
        logger.info(
            "[CallVerifier] STATE_TRANSITION: %s -> %s | elapsed=%.2fs | reason=%r",
            old_state.value,
            new_state.value,
            elapsed,
            reason,
        )

    def transition_to(self, new_state: CallVerifierState, reason: str = ""):
        """Explicitly transition to a new lifecycle state."""
        self._record_transition(new_state, reason)

    def poll_condition(
        self,
        predicate: Callable[[], Optional[Any]],
        timeout: float,
        poll_interval: float = POLL_INTERVAL,
        description: str = "condition",
    ) -> Optional[Any]:
        """
        Polls a predicate callable until it returns a truthy value or timeout expires.
        Zero fixed sleep -- exits immediately upon predicate success.
        """
        start = time.time()
        while time.time() - start < timeout:
            res = predicate()
            if res:
                return res
            time.sleep(poll_interval)
        logger.warning("[CallVerifier] Timeout after %.2fs waiting for %s", timeout, description)
        return None

    def verify_call_screen(
        self,
        get_whatsapp_window_fn: Callable[[], Any],
        timeout: float = CALL_SCREEN_TIMEOUT,
    ) -> Tuple[bool, str]:
        """
        Polls for active call screen markers (e.g. 'Calling', 'Ringing', 'End call')
        in the WhatsApp UIA tree or separate call popup windows.
        Includes 1 retry before marking FAILED.
        """
        self.transition_to(CallVerifierState.CALL_SCREEN, "Searching for call screen markers")

        try:
            import uiautomation as auto
        except ImportError:
            self.transition_to(CallVerifierState.FAILED, "uiautomation not available")
            return False, "UI automation library unavailable"

        def _check_markers() -> Optional[str]:
            win = get_whatsapp_window_fn()
            controls_to_check = []
            if win and win.Exists(0, 0):
                controls_to_check.append(win)

            # WhatsApp sometimes spawns a separate top-level call window
            try:
                for top_win in auto.GetRootControl().GetChildren():
                    try:
                        w_name = (top_win.Name or "").lower()
                        w_cls = (top_win.ClassName or "").lower()
                        if any(m.lower() in w_name for m in ("call", "calling", "ringing")):
                            logger.info("[CallVerifier] Detected call window by title: %r (Class=%s)", top_win.Name, w_cls)
                            return top_win.Name
                        if "whatsapp" in w_name or "winui" in w_cls:
                            if top_win.NativeWindowHandle != (win.NativeWindowHandle if win else 0):
                                controls_to_check.append(top_win)
                    except Exception:
                        pass
            except Exception:
                pass

            for root_ctrl in controls_to_check:
                try:
                    for c, depth in auto.WalkControl(root_ctrl, maxDepth=10):
                        name = (c.Name or "").strip()
                        lower_name = name.lower()
                        ctype = c.ControlTypeName or ""

                        # Check text or button name against active call markers
                        for marker in CALL_SCREEN_ACTIVE_MARKERS:
                            if marker.lower() in lower_name:
                                # Confirm it's not the sidebar tab
                                r = c.BoundingRectangle
                                if r and r.left < 100 and lower_name == "calls":
                                    continue
                                logger.info(
                                    "[CallVerifier] Detected call marker: %r (Type=%s, Aid=%r, Rect=%s)",
                                    name, ctype, c.AutomationId, r
                                )
                                return marker
                except Exception:
                    pass
            return None

        # Attempt 1: Poll up to timeout
        detected = self.poll_condition(
            _check_markers,
            timeout=timeout,
            poll_interval=POLL_INTERVAL,
            description="Call screen active markers",
        )

        if detected:
            self.transition_to(CallVerifierState.RINGING, f"Verified active call marker: {detected!r}")
            return True, f"Verified active call marker: {detected!r}"

        # Retry once with a brief 1.5s window
        logger.info("[CallVerifier] Marker not seen on first attempt, retrying inspection once...")
        detected = self.poll_condition(
            _check_markers,
            timeout=2.0,
            poll_interval=0.4,
            description="Call screen retry",
        )

        if detected:
            self.transition_to(CallVerifierState.RINGING, f"Verified active call marker on retry: {detected!r}")
            return True, f"Verified active call marker on retry: {detected!r}"

        self.transition_to(CallVerifierState.FAILED, "Call screen markers never appeared within timeout")
        return False, "Call screen markers never appeared within timeout"
