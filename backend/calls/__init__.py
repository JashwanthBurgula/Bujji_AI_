"""
calls — Platform-neutral phone-call control.

AI / action engine talks only to CallManager.
Windows adapter never claims cellular audio injection.
Android/iOS adapters are stubs for the future native clients.
"""
from __future__ import annotations

from calls.manager import CallManager, get_call_manager, set_call_manager
from calls.models import BUJJI_INTRO, CallInfo, CallState

__all__ = [
    "CallManager", "get_call_manager", "set_call_manager",
    "CallState", "CallInfo", "BUJJI_INTRO",
]
