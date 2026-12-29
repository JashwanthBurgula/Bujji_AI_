"""
tools/action_tool.py -- Registers the OS Action Engine V1 into the ToolRouter.

THE BUG THIS FILE FIXES:
  actions/, intent/ existed on disk and passed 36/36 unit tests.
  Zero tools were registered in tool_router for OPEN_APP / OPEN_CAMERA / OPEN_URL.
  "Open WhatsApp" -> no Tool matched -> LLM improvised a spoken reply.
  WhatsApp never opened. This file is the missing wiring.

WHAT THIS FILE DOES:
  make_action_handler(store) returns a ToolRouter-compatible handler.
  When tool_router.route() calls it, it runs:
    1. parse_intent(user_text)       -- rule-based, no LLM
    2. action_router.route(intent)   -- REAL execution BEFORE confirmation
    3. returns result.message        -- spoken AFTER execution

STRUCTURED LOGGING ([ACTION] prefix):
  [ACTION] Raw command: Open WhatsApp
  [ACTION] Parsed intent: OPEN_APP
  [ACTION] Target: WhatsApp
  [ACTION] Routing to ActionRouter
  [ACTION] Launch result: SUCCESS
  [ACTION] Returning execution result to voice loop
"""
from __future__ import annotations

import logging

from actions.action_router import ActionRouter
from actions.models import ActionType
# NOTE: parse_intent is imported lazily inside make_action_handler() to avoid
# circular import: intent/parser.py -> tools.schedule_tool -> tools/__init__.py
#                  -> tools/action_tool.py -> intent/parser.py
from memory.reminders import ReminderStore

logger = logging.getLogger("bujji.action_tool")

# OS action types handled here (scheduler handles timer/alarm variants)
_OS_ACTION_TYPES = frozenset({
    ActionType.OPEN_APP,
    ActionType.CLOSE_APP,
    ActionType.OPEN_CAMERA,
    ActionType.OPEN_URL,
    ActionType.COMPOUND_OPEN,
    ActionType.SYSTEM_ACTION,
    ActionType.PLAY_MUSIC,
    ActionType.PLAY_TRACK,
    ActionType.PLAY_SOUNDTRACK,
    ActionType.PAUSE_MUSIC,
    ActionType.NEXT_TRACK,
    ActionType.PREVIOUS_TRACK,
    ActionType.READ_NOTIFICATIONS,
    ActionType.ANSWER_CALL,
    ActionType.DECLINE_CALL,
    ActionType.SPEAK_ON_CALL,
    ActionType.TAKE_SCREENSHOT,
    ActionType.MUTE_AUDIO,
    ActionType.UNMUTE_AUDIO,
    ActionType.CHANGE_VOLUME,
    ActionType.LOCK_SCREEN,
    ActionType.SEARCH_WEB,
    ActionType.SEARCH_CHATGPT,
    ActionType.SEARCH_YOUTUBE,
    ActionType.WINDOW_CONTROL,
    ActionType.SCROLL,
    ActionType.BRIGHTNESS,
    ActionType.BROWSER_NAV,
    ActionType.TYPE_TEXT,
})

# Scheduler intents -- do NOT steal these; let the scheduler tool handle them
_SCHEDULER_TYPES = frozenset({
    ActionType.SET_TIMER,
    ActionType.CANCEL_TIMER,
    ActionType.GET_TIMER_STATUS,
    ActionType.SET_ALARM,
    ActionType.CANCEL_ALARM,
    ActionType.LIST_ALARMS,
})


def make_action_handler(store: ReminderStore):
    """
    Returns a ToolRouter-compatible handler: Callable[[str], str].

    Execution happens BEFORE confirmation (no false confirmations).
    TTS is downstream -- this function never touches it.
    """
    _router = ActionRouter(store)

    def handler(user_text: str) -> str:
        # Lazy import to break circular: intent.parser -> tools.schedule_tool -> tools.__init__
        from intent.parser import parse_intent

        text = user_text.strip()

        # Step 1: Parse intent
        intent = parse_intent(text)

        # Step 2: Guard -- only handle OS actions, let scheduler handle timers/alarms
        if intent.intent == ActionType.UNKNOWN:
            logger.debug("[ACTION] parse_intent->UNKNOWN for %r, skip", text[:60])
            return "[action_tool]: no OS action intent"

        if intent.intent in _SCHEDULER_TYPES:
            logger.debug("[ACTION] %s is scheduler intent, skip", intent.intent)
            return f"[action_tool]: scheduler intent {intent.intent}"

        if intent.intent not in _OS_ACTION_TYPES:
            logger.debug("[ACTION] %s not an OS action, skip", intent.intent)
            return f"[action_tool]: skipped {intent.intent}"

        # Step 3: Structured log trail (proof of dispatch)
        logger.info("[ACTION] Raw command: %s", text[:80])
        logger.info("[ACTION] Parsed intent: %s", intent.intent)
        logger.info("[ACTION] Target: %s", intent.target or "(none)")
        logger.info("[ACTION] Duration: %s", intent.duration_seconds)
        logger.info("[ACTION] Routing to ActionRouter")

        # Seam 2: Standalone fail-closed guard (no-op when BUJJI_KERNEL_GUARD=false).
        from kernel_bridge.guard import check_tool_guard

        guard_res = check_tool_guard(
            "action_engine",
            {"intent": str(intent.intent), "target": str(intent.target or "")},
            target=str(intent.target or ""),
            raw_text=text,
        )
        if guard_res is not None and not guard_res.allowed:
            return guard_res.spoken_message or "Blocked by safety policy."

        # Step 4: REAL execution -- must happen BEFORE confirmation
        try:
            result = _router.route(intent)
        except Exception as e:
            logger.error("[ACTION] ActionRouter.route crashed: %s", e, exc_info=True)
            return (
                f"I ran into an error trying to "
                f"{intent.intent.lower().replace('_', ' ')}: {e}"
            )

        # Step 5: Log result
        status = "SUCCESS" if result.success else f"FAILED ({result.message})"
        logger.info("[ACTION] Launch result: %s", status)
        logger.info("[ACTION] Returning execution result to voice loop")

        return result.message

    return handler
