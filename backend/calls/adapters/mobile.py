"""Future Android/iOS adapters — not implemented on this desktop build."""
from __future__ import annotations

from typing import Optional

from calls.models import CallInfo, CallState


class MobileCallAdapter:
    """
    Placeholder for TelecomManager (Android) / CallKit (iOS).
    iOS third-party apps cannot intercept arbitrary cellular calls.
    Android InCallService requires a default-dialer / role privilege.
    """
    platform = "mobile"

    def __init__(self, os_name: str = "android"):
        self.os_name = os_name
        self._current: Optional[CallInfo] = None

    def get_current_call(self) -> Optional[CallInfo]:
        return self._current

    def answer_call(self, call: CallInfo) -> tuple[bool, str]:
        if call.state not in (CallState.INCOMING, CallState.RINGING, CallState.ANSWERING):
            return False, "No incoming call to answer."
        call.state = CallState.ACTIVE
        self._current = call
        return True, "Call answered on the mobile adapter."

    def reject_call(self, call: CallInfo) -> tuple[bool, str]:
        if call.state not in (CallState.INCOMING, CallState.RINGING, CallState.ACTIVE):
            return False, "No call to reject."
        call.state = CallState.REJECTED
        self._current = None
        return True, "Call rejected."

    def end_call(self, call: CallInfo) -> tuple[bool, str]:
        if call.state not in (CallState.ACTIVE, CallState.ANSWERING):
            return False, "No active call to end."
        call.state = CallState.ENDED
        self._current = None
        return True, "Call ended."

    def can_inject_call_audio(self) -> bool:
        # Only a privileged native InCallService / ConnectionService can do this.
        return False
