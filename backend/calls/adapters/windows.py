"""Windows call adapter — Phone Link is a workaround, not cellular audio."""
from __future__ import annotations

from typing import Optional

from calls.models import CallInfo, CallState


class WindowsCallAdapter:
    platform = "windows"

    def __init__(self, incoming: Optional[CallInfo] = None):
        self._incoming = incoming

    def set_incoming(self, call: Optional[CallInfo]) -> None:
        self._incoming = call

    def get_current_call(self) -> Optional[CallInfo]:
        return self._incoming

    def answer_call(self, call: CallInfo) -> tuple[bool, str]:
        return (
            False,
            "This Windows PC cannot answer a cellular call or inject Bujji's voice into it. "
            "Use Phone Link to pick up manually, or the Bujji mobile client when it ships.",
        )

    def reject_call(self, call: CallInfo) -> tuple[bool, str]:
        return (
            False,
            "This Windows PC cannot reject a cellular call. Use the phone or Phone Link.",
        )

    def end_call(self, call: CallInfo) -> tuple[bool, str]:
        return (
            False,
            "This Windows PC cannot hang up a cellular call.",
        )

    def can_inject_call_audio(self) -> bool:
        return False
