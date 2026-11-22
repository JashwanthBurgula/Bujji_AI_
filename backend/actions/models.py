"""
actions/models.py -- Structured intent and result types for the OS Action Engine V1.

The LLM/NLP layer produces an intent dict which is validated here.
Invalid output falls back to ActionIntent(UNKNOWN) -- never crashes the voice loop.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional


class ActionType:
    OPEN_APP          = "OPEN_APP"
    OPEN_CAMERA       = "OPEN_CAMERA"
    OPEN_URL          = "OPEN_URL"
    SET_TIMER         = "SET_TIMER"
    CANCEL_TIMER      = "CANCEL_TIMER"
    GET_TIMER_STATUS  = "GET_TIMER_STATUS"
    SET_ALARM         = "SET_ALARM"
    CANCEL_ALARM      = "CANCEL_ALARM"
    LIST_ALARMS       = "LIST_ALARMS"
    SYSTEM_ACTION     = "SYSTEM_ACTION"
    UNKNOWN           = "UNKNOWN"

    # OS Assistant V2 — implemented
    TAKE_SCREENSHOT   = "TAKE_SCREENSHOT"
    MUTE_AUDIO        = "MUTE_AUDIO"
    CHANGE_VOLUME     = "CHANGE_VOLUME"
    LOCK_SCREEN       = "LOCK_SCREEN"
    SEARCH_WEB        = "SEARCH_WEB"
    PLAY_MUSIC        = "PLAY_MUSIC"
    PLAY_TRACK        = "PLAY_TRACK"
    PLAY_SOUNDTRACK   = "PLAY_SOUNDTRACK"
    RESUME_MUSIC      = "RESUME_MUSIC"
    PAUSE_MUSIC       = "PAUSE_MUSIC"
    NEXT_TRACK        = "NEXT_TRACK"
    PREVIOUS_TRACK    = "PREVIOUS_TRACK"
    READ_NOTIFICATIONS = "READ_NOTIFICATIONS"
    ANSWER_CALL       = "ANSWER_CALL"
    DECLINE_CALL      = "DECLINE_CALL"
    SPEAK_ON_CALL     = "SPEAK_ON_CALL"
    COMPOUND_OPEN     = "COMPOUND_OPEN"
    SEARCH_CHATGPT    = "SEARCH_CHATGPT"
    MAKE_CALL         = "MAKE_CALL"
    CLOSE_APP         = "CLOSE_APP"
    SEARCH_YOUTUBE    = "SEARCH_YOUTUBE"
    UNMUTE_AUDIO      = "UNMUTE_AUDIO"
    WINDOW_CONTROL    = "WINDOW_CONTROL"
    SCROLL            = "SCROLL"
    BRIGHTNESS        = "BRIGHTNESS"
    BROWSER_NAV       = "BROWSER_NAV"
    TYPE_TEXT         = "TYPE_TEXT"

    # Future V3+ (stubs)
    SHUTDOWN          = "SHUTDOWN"
    RESTART           = "RESTART"
    OPEN_FOLDER       = "OPEN_FOLDER"
    OPEN_FILE         = "OPEN_FILE"
    SEND_MESSAGE      = "SEND_MESSAGE"

    # All implemented types
    IMPLEMENTED = frozenset({
        "OPEN_APP", "CLOSE_APP", "OPEN_CAMERA", "OPEN_URL", "COMPOUND_OPEN",
        "SET_TIMER", "CANCEL_TIMER", "GET_TIMER_STATUS",
        "SET_ALARM", "CANCEL_ALARM", "LIST_ALARMS",
        "SYSTEM_ACTION", "UNKNOWN",
        "TAKE_SCREENSHOT", "MUTE_AUDIO", "UNMUTE_AUDIO", "CHANGE_VOLUME", "LOCK_SCREEN",
        "SEARCH_WEB", "SEARCH_YOUTUBE", "PLAY_MUSIC", "PLAY_TRACK", "PLAY_SOUNDTRACK",
        "RESUME_MUSIC", "PAUSE_MUSIC", "NEXT_TRACK", "PREVIOUS_TRACK",
        "READ_NOTIFICATIONS", "ANSWER_CALL", "DECLINE_CALL", "SPEAK_ON_CALL", "MAKE_CALL", "SEARCH_CHATGPT",
        "WINDOW_CONTROL", "SCROLL", "BRIGHTNESS", "BROWSER_NAV", "TYPE_TEXT",
    })

    @classmethod
    def all_types(cls):
        return {v for k, v in cls.__dict__.items()
                if not k.startswith("_") and isinstance(v, str)}


@dataclass
class ActionIntent:
    """Validated structured intent -- output of the intent parser."""
    intent:           str             = "UNKNOWN"
    target:           Optional[str]  = None   # app name, URL, etc.
    duration_seconds: Optional[int]  = None   # for SET_TIMER
    alarm_time:       Optional[str]  = None   # for SET_ALARM (natural language string)
    extra:            Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ActionIntent":
        """
        Deserialize from a dict. Unknown or malformed intents fall back to UNKNOWN.
        This is the safe boundary between LLM output and the action layer.
        """
        try:
            intent_raw = str(d.get("intent", "UNKNOWN")).upper().strip()
            # Validate against known types -- reject injected strings
            if intent_raw not in ActionType.all_types():
                intent_raw = "UNKNOWN"
            return cls(
                intent           = intent_raw,
                target           = d.get("target"),
                duration_seconds = _safe_int(d.get("duration_seconds")),
                alarm_time       = d.get("alarm_time"),
                extra            = {k: v for k, v in d.items()
                                    if k not in ("intent", "target", "duration_seconds", "alarm_time")},
            )
        except Exception:
            return cls()  # UNKNOWN on any deserialization error


def _safe_int(v: Any) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


@dataclass
class ActionResult:
    """Structured result returned by every action executor."""
    success: bool
    action:  str
    message: str
    target:  Optional[str]  = None
    data:    Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "action":  self.action,
            "message": self.message,
            "target":  self.target,
            "data":    self.data,
        }
