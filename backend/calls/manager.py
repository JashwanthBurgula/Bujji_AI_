"""CallManager — AI-facing call control. No LLM, no OS APIs inlined here."""
from __future__ import annotations

import logging
from typing import Optional

from actions.models import ActionResult, ActionType
from calls.adapters.windows import WindowsCallAdapter
from calls.models import BUJJI_INTRO, CallInfo, CallState

logger = logging.getLogger("bujji.calls")


class CallManager:
    def __init__(self, adapter=None, owner_name: str = "Jashwanth"):
        self.adapter = adapter or WindowsCallAdapter()
        self.owner_name = owner_name

    def intro_text(self) -> str:
        return BUJJI_INTRO.replace("Jashwanth", self.owner_name)

    def get_current_call(self) -> Optional[CallInfo]:
        return self.adapter.get_current_call()

    def answer(self) -> ActionResult:
        call = self.get_current_call()
        logger.info("[CALL] action=answer platform=%s state=%s",
                    getattr(self.adapter, "platform", "?"),
                    call.state if call else CallState.IDLE)
        if call is None or call.state not in (CallState.INCOMING, CallState.RINGING):
            return ActionResult(
                success=False, action=ActionType.ANSWER_CALL,
                message="There is no incoming call I can control on this device.",
                data={"status": "INVALID_REQUEST", "call_state": CallState.IDLE.value,
                      "platform": getattr(self.adapter, "platform", "unknown")},
            )
        call.state = CallState.ANSWERING
        ok, msg = self.adapter.answer_call(call)
        if not ok:
            call.state = CallState.FAILED
            return ActionResult(
                success=False, action=ActionType.ANSWER_CALL,
                message=msg,
                data={"status": "UNAVAILABLE", "call_state": call.state.value,
                      "platform": self.adapter.platform,
                      "audio_inject": self.adapter.can_inject_call_audio()},
            )
        call.state = CallState.ACTIVE
        spoken = self.intro_text()
        return ActionResult(
            success=True, action=ActionType.ANSWER_CALL,
            message=spoken if self.adapter.can_inject_call_audio() else msg,
            data={"status": "SUCCESS", "call_state": call.state.value,
                  "speak_text": spoken, "audio_inject": self.adapter.can_inject_call_audio()},
        )

    def reject(self) -> ActionResult:
        call = self.get_current_call()
        logger.info("[CALL] action=reject platform=%s state=%s",
                    getattr(self.adapter, "platform", "?"),
                    call.state if call else CallState.IDLE)
        if call is None or call.state not in (CallState.INCOMING, CallState.RINGING, CallState.ACTIVE):
            return ActionResult(
                success=False, action=ActionType.DECLINE_CALL,
                message="There is no call I can reject on this device.",
                data={"status": "INVALID_REQUEST", "call_state": CallState.IDLE.value},
            )
        ok, msg = self.adapter.reject_call(call)
        return ActionResult(
            success=ok, action=ActionType.DECLINE_CALL, message=msg,
            data={"status": "SUCCESS" if ok else "UNAVAILABLE",
                  "call_state": call.state.value},
        )

    def end(self) -> ActionResult:
        call = self.get_current_call()
        if call is None or call.state not in (CallState.ACTIVE, CallState.ANSWERING):
            return ActionResult(
                success=False, action=ActionType.DECLINE_CALL,
                message="There is no active call to end.",
                data={"status": "INVALID_REQUEST"},
            )
        ok, msg = self.adapter.end_call(call)
        return ActionResult(success=ok, action=ActionType.DECLINE_CALL, message=msg,
                            data={"status": "SUCCESS" if ok else "UNAVAILABLE"})

    def speak_intro(self, extra: Optional[str] = None) -> ActionResult:
        text = extra.strip() if extra and extra.strip() else self.intro_text()
        inject = self.adapter.can_inject_call_audio()
        if not inject:
            return ActionResult(
                success=False, action=ActionType.SPEAK_ON_CALL,
                message=(
                    "I can speak that greeting on this PC's speakers, but Windows cannot "
                    "put Bujji's voice into a live cellular call. That needs the mobile client."
                ),
                data={"status": "UNAVAILABLE", "speak_text": text, "audio_inject": False},
            )
        return ActionResult(
            success=True, action=ActionType.SPEAK_ON_CALL,
            message=text,
            data={"status": "SUCCESS", "speak_text": text, "audio_inject": True},
        )


_mgr: Optional[CallManager] = None


def get_call_manager() -> CallManager:
    global _mgr
    if _mgr is None:
        _mgr = CallManager()
    return _mgr


def set_call_manager(mgr: CallManager) -> None:
    global _mgr
    _mgr = mgr
