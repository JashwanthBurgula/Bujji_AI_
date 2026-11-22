# -*- coding: utf-8 -*-
"""
tools/schedule_tool.py -- Phase 6B.1: Unified natural-language scheduling tool.

Handles: reminders, alarms, timers.
All user-facing times interpreted in Asia/Kolkata (IST = UTC+5:30).
Stores UTC in SQLite via ReminderStore.add().

Bug fixes delivered:
  BUG1: "after one minute" now parsed correctly (_DELTA_RE matches "after")
  BUG2: "5.23 p.m." dot-format time now parsed (_AMPM_RE handles dot separator)
  BUG3: All times converted from IST correctly (no more UTC offset errors)
  BUG7: Confirmation only spoken AFTER successful DB write (no false confirms)
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional, Tuple

from memory.reminders import (
    ReminderStore,
    IST,
    utc_now,
    to_utc_iso,
    parse_utc_iso,
    format_ist,
    ist_now,
)

logger = logging.getLogger("bujji.tools.schedule")


# ---- Word number table --------------------------------------------------------

_WORD_NUMS: Dict[str, int] = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "sixty": 60, "ninety": 90,
    "half": 30, "quarter": 15,
}

# Named times -> (hour, minute) in IST local clock
_NAMED_TIMES: Dict[str, Tuple[int, int]] = {
    "midnight": (0, 0), "noon": (12, 0), "midday": (12, 0),
    "morning": (8, 0), "afternoon": (14, 0),
    "evening": (18, 0), "tonight": (20, 0), "night": (20, 0),
}

# ---- Regex patterns -----------------------------------------------------------

# 12h AM/PM: handles "5 PM", "5:30 PM", "5.23 p.m.", "8am"
# Key: the minute group matches after colon OR dot separator
_AMPM_RE = re.compile(
    r"(?P<hour>\d{1,2})"
    r"(?:[:.]\s*(?P<min>\d{2}))?"
    r"\s*"
    r"(?P<ampm>[aApP]\.?\s*[mM]\.?)",
    re.IGNORECASE,
)

# 24h HH:MM
_24H_RE = re.compile(r"\b(?P<hour>\d{1,2}):(?P<min>\d{2})\b")

# Duration with "in"/"after": "in 30 minutes", "after one minute", "after 90 seconds"
_WORD_ALTS = "|".join(sorted(_WORD_NUMS.keys(), key=len, reverse=True))
_DELTA_RE = re.compile(
    r"(?:in|after)\s+"
    r"(?P<val>(?:" + _WORD_ALTS + r"|\d+))"
    r"\s*"
    r"(?P<unit>second|minute|hour|day|week|an?\s+hour|a\s+minute)s?",
    re.IGNORECASE,
)

# Pure duration without in/after: "set a timer for 10 minutes", "5 minute timer"
_PURE_DUR_RE = re.compile(
    r"(?:for\s+|set\s+a?\s+)?"
    r"(?P<val>(?:" + _WORD_ALTS + r"|\d+))"
    r"\s*(?:-)?\s*"
    r"(?P<unit>second|minute|hour|day|week)s?"
    r"(?:\s+(?:timer|alarm|reminder))?",
    re.IGNORECASE,
)

_TOMORROW_RE = re.compile(r"\btomorrow\b", re.IGNORECASE)

_DAILY_RE  = re.compile(r"\bdaily\b|\bevery\s+day\b|\bweekdays\b", re.IGNORECASE)
_WEEKLY_RE = re.compile(r"\bweekly\b|\bevery\s+week\b|\bevery\s+\w+day\b", re.IGNORECASE)
_HOURLY_RE = re.compile(r"\bhourly\b|\bevery\s+hour\b", re.IGNORECASE)

# Event type triggers
_TIMER_TRIG_RE = re.compile(
    r"\b(?:set\s+(?:a\s+)?(?:\w+[-\s]?)?timer|timer\s+for|start\s+(?:a\s+)?timer)\b",
    re.IGNORECASE,
)
_ALARM_TRIG_RE = re.compile(
    r"\b(?:set\s+(?:an?\s+)?alarm|alarm\s+(?:at|for|in|after|tomorrow)"
    r"|wake\s+me\s+(?:up)?|alarm\s+tomorrow)\b",
    re.IGNORECASE,
)
_REMIND_TRIG_RE = re.compile(
    r"\b(?:remind\s+me|set\s+(?:a\s+)?reminder|daily\s+reminder|set\s+(?:a\s+)?daily)\b",
    re.IGNORECASE,
)

# Management patterns
_LIST_RE = re.compile(
    r"\b(?:list|show|what|any|do\s+i\s+have)\b.{0,30}\b(?:reminder|alarm|timer)s?\b",
    re.IGNORECASE,
)
_CANCEL_RE = re.compile(
    r"\b(?:cancel|delete|remove|clear|stop)\b\s+"
    r"(?:(?:all|my|the)\s+)?"
    r"(?P<etype>reminder|alarm|timer)s?\b"
    r"(?:\s+for\b.{0,80}?(?P<kw>[^?!.]+))?",
    re.IGNORECASE,
)
_TIMELEFT_RE = re.compile(
    r"\b(?:how\s+(?:much\s+)?(?:time|long)|time\s+(?:left|remaining|until)"
    r"|is\s+(?:my|the)\s+timer)\b",
    re.IGNORECASE,
)

# Reminder intent: extracts the "to X" or "for X" clause
_INTENT_RE = re.compile(r"\b(?:to|for|that|:)\s+(?P<intent>.+)", re.IGNORECASE)


# ---- Helpers -----------------------------------------------------------------

def _word_to_num(token: str) -> Optional[int]:
    token = token.strip().lower()
    if token.isdigit():
        return int(token)
    return _WORD_NUMS.get(token)


def _to_seconds(val: int, unit: str) -> int:
    unit = unit.lower().split()[0]
    if unit in ("an", "a"):
        unit = "hour"
    return val * {"second": 1, "minute": 60, "hour": 3600, "day": 86400, "week": 604800}.get(unit, 60)


def _parse_duration_seconds(text: str) -> Optional[int]:
    """Parse 'in/after N unit' or pure 'N unit' duration. Returns seconds or None."""
    # "in/after N unit" first (BUG1 fix: handles "after")
    m = _DELTA_RE.search(text)
    if m:
        val = _word_to_num(m.group("val"))
        if val is not None and val > 0:
            return _to_seconds(val, m.group("unit"))
    # Pure duration (for timers)
    m = _PURE_DUR_RE.search(text)
    if m:
        val = _word_to_num(m.group("val"))
        if val is not None and val > 0:
            return _to_seconds(val, m.group("unit"))
    return None


def _parse_clock_time_ist(text: str) -> Optional[datetime]:
    """
    Parse a specific clock time -> IST-aware datetime.
    BUG2 fix: handles dot-separator "5.23 p.m." via _AMPM_RE.
    """
    now_ist = ist_now()

    # Named times
    for name, (h, mi) in _NAMED_TIMES.items():
        if re.search(r"\b" + re.escape(name) + r"\b", text, re.IGNORECASE):
            target = now_ist.replace(hour=h, minute=mi, second=0, microsecond=0)
            if _TOMORROW_RE.search(text):
                target += timedelta(days=1)
            elif target <= now_ist:
                target += timedelta(days=1)
            return target

    # 12h AM/PM (BUG2: dot-format "5.23 p.m." handled by [:.] in regex)
    m = _AMPM_RE.search(text)
    if m:
        hour   = int(m.group("hour"))
        min_s  = (m.group("min") or "0").replace(" ", "")
        minute = int(min_s)
        ampm   = (m.group("ampm") or "").lower().replace(".", "").replace(" ", "")
        if ampm == "pm" and hour != 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
        hour %= 24
        target = now_ist.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if _TOMORROW_RE.search(text):
            target += timedelta(days=1)
        elif target <= now_ist:
            target += timedelta(days=1)
        return target

    # 24h HH:MM
    m = _24H_RE.search(text)
    if m:
        hour   = int(m.group("hour")) % 24
        minute = int(m.group("min"))
        target = now_ist.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if _TOMORROW_RE.search(text):
            target += timedelta(days=1)
        elif target <= now_ist:
            target += timedelta(days=1)
        return target

    return None


def _detect_event_type(text: str) -> str:
    if _TIMER_TRIG_RE.search(text):
        return "timer"
    if _ALARM_TRIG_RE.search(text):
        return "alarm"
    if _REMIND_TRIG_RE.search(text):
        return "reminder"
    return "reminder"


def _parse_fire_time(text: str, event_type: str) -> Optional[datetime]:
    """Determine IST-aware fire datetime. Returns None if unparseable."""
    now_ist = ist_now()
    secs = _parse_duration_seconds(text)
    if secs is not None and secs > 0:
        return now_ist + timedelta(seconds=secs)
    clock = _parse_clock_time_ist(text)
    if clock:
        return clock
    repeat = _parse_repeat(text)
    if repeat == "hourly":
        return now_ist + timedelta(hours=1)
    if repeat == "daily":
        t = now_ist.replace(hour=8, minute=0, second=0, microsecond=0)
        return t if t > now_ist else t + timedelta(days=1)
    if repeat == "weekly":
        return now_ist + timedelta(weeks=1)
    return None


def _parse_repeat(text: str) -> Optional[str]:
    if _HOURLY_RE.search(text):
        return "hourly"
    if _DAILY_RE.search(text):
        return "daily"
    if _WEEKLY_RE.search(text):
        return "weekly"
    return None


def _extract_intent(text: str, event_type: str) -> str:
    if event_type == "alarm":
        return "Alarm"
    if event_type == "timer":
        secs = _parse_duration_seconds(text)
        if secs:
            if secs % 3600 == 0:
                return f"{secs // 3600}-hour timer"
            if secs % 60 == 0:
                return f"{secs // 60}-minute timer"
            return f"{secs}-second timer"
        return "Timer"
    # reminder
    m = _INTENT_RE.search(text)
    if m:
        intent = m.group("intent").strip()
        # Strip leading "for " / "to " captured by the regex lookahead
        intent = re.sub(r"^(?:for|to|that)\s+", "", intent, flags=re.IGNORECASE).strip()
        # Strip trailing clock times
        intent = re.sub(r"\b(?:at|by)\s+\d.*$", "", intent, flags=re.IGNORECASE).strip()
        # Strip trailing time-of-day when they appear at the END (not as compound nouns)
        # "call mom tomorrow morning" -> "call mom" but NOT "morning briefing" -> ""
        intent = re.sub(
            r"\s+(?:tomorrow|today|tonight)\b.*$",
            "", intent, flags=re.IGNORECASE
        ).strip()
        if len(intent) >= 3 and intent.lower() not in {"me", "you", "the", "it"}:
            return intent
    cleaned = re.sub(
        r"^(?:remind\s+me|set\s+(?:a\s+)?reminder|daily\s+reminder)\s*",
        "", text.strip(), flags=re.IGNORECASE
    )
    cleaned = re.sub(r"\b(?:at|in|by|on|after)\s+\S+.*", "", cleaned, flags=re.IGNORECASE).strip()
    return cleaned or text[:80]


# ---- Handler factory ---------------------------------------------------------

def make_schedule_handler(store: ReminderStore):
    """
    Returns a ToolRouter-compatible handler(str -> str).
    Confirmation ONLY issued after successful DB write (BUG7 fix).
    """

    def _fmt_time_left(remind_at_iso: str) -> str:
        now   = utc_now().replace(tzinfo=None)
        fire  = parse_utc_iso(remind_at_iso)
        total = int(max(0, (fire - now).total_seconds()))
        h, rem = divmod(total, 3600)
        m, s   = divmod(rem, 60)
        parts  = []
        if h:         parts.append(f"{h} hour{'s' if h > 1 else ''}")
        if m:         parts.append(f"{m} minute{'s' if m > 1 else ''}")
        if s and not h: parts.append(f"{s} second{'s' if s > 1 else ''}")
        return " ".join(parts) or "any moment now"

    def handler(user_text: str) -> str:
        text = user_text.strip()

        # Time-left query
        if _TIMELEFT_RE.search(text):
            for etype in ("timer", "alarm", "reminder"):
                if etype in text.lower():
                    nxt = store.get_next(event_type=etype)
                    if nxt:
                        return f"Your {etype} fires in {_fmt_time_left(nxt['remind_at'])}."
                    return f"You have no active {etype}."
            nxt = store.get_next()
            if nxt:
                return f"Your next {nxt['event_type']} fires in {_fmt_time_left(nxt['remind_at'])}."
            return "You have no active events."

        # Cancel
        mc = _CANCEL_RE.search(text)
        if mc:
            etype = mc.group("etype").lower().rstrip("s")
            kw    = (mc.group("kw") or "").strip()
            if etype == "alarm":
                from actions.os_alarm import detach_alarms
                items = store.list_active(event_type="alarm")
                if kw and not re.match(r"^(?:all|my|the|any)?\s*$", kw, re.IGNORECASE):
                    items = [i for i in items if kw.lower() in (i.get("message") or "").lower()]
                detach_alarms(store, items)
            if not kw or re.match(r"^(?:all|my|the|any)?\s*$", kw, re.IGNORECASE):
                count = store.cancel_all_by_type(etype)
                return (f"Cancelled all {count} active {etype}(s)." if count
                        else f"You have no active {etype}s to cancel.")
            count = store.cancel_by_keyword(kw, event_type=etype)
            return (f"Cancelled {count} {etype}(s) matching '{kw}'." if count
                    else f"No active {etype}s found matching '{kw}'.")

        # List
        if _LIST_RE.search(text):
            etype_filter = next(
                (e for e in ("reminder", "alarm", "timer") if e in text.lower()), None
            )
            items = store.list_active(event_type=etype_filter)
            label = etype_filter or "scheduled event"
            if not items:
                return f"You have no active {label}s."
            lines = [f"Your active {label}s:"]
            for r in items:
                fire_str = format_ist(parse_utc_iso(r["remind_at"]))
                line = f"  #{r['id']}: {r['message']} -- {fire_str}"
                if r.get("repeat"):
                    line += f" (repeats {r['repeat']})"
                lines.append(line)
            return "\n".join(lines)

        # Detect event type
        event_type = _detect_event_type(text)
        if event_type == "reminder" and not _REMIND_TRIG_RE.search(text):
            return "[schedule_tool]: no scheduling trigger found."

        # Parse fire time
        fire_time_ist = _parse_fire_time(text, event_type)
        if fire_time_ist is None:
            return (
                f"I couldn't understand the time for that {event_type}. "
                "Try: 'Set a timer for 10 minutes' or 'Set an alarm for 7 PM'."
            )

        repeat  = _parse_repeat(text)
        message = _extract_intent(text, event_type)

        if event_type == "alarm":
            dup = store.find_duplicate_alarm(to_utc_iso(fire_time_ist))
            if dup:
                fire_str = format_ist(parse_utc_iso(dup["remind_at"]))
                return f"You already have an alarm for {fire_str}."

        # DB write MUST succeed before any confirmation (BUG7 fix)
        try:
            rid = store.add(
                message    = message,
                remind_at  = fire_time_ist,
                event_type = event_type,
                language   = "en",
                repeat     = repeat,
            )
        except Exception as e:
            logger.error("Failed to persist %s: %s", event_type, e)
            return f"Sorry, I couldn't save that {event_type}: {e}"

        fire_utc_naive = fire_time_ist.astimezone(timezone.utc).replace(tzinfo=None)
        fire_str   = format_ist(fire_utc_naive)
        repeat_str = f" (repeating {repeat})" if repeat else ""

        if event_type == "timer":
            from actions.os_alarm import attach_native_alarm
            try:
                attach_native_alarm(store, rid, fire_time_ist)
            except Exception:
                pass
            try:
                import os
                os.startfile("ms-clock:timer")
            except Exception:
                pass
            return (
                f"Timer set! I'll alert you about your {message} "
                f"at {fire_str}{repeat_str}. (#{rid})"
            )
        if event_type == "alarm":
            from actions.os_alarm import attach_native_alarm
            native = attach_native_alarm(store, rid, fire_time_ist)
            try:
                import os
                os.startfile("ms-clock:alarm")
            except Exception:
                pass
            if native:
                return f"Alarm set for {fire_str}{repeat_str}."
            return (
                f"Alarm saved for {fire_str}{repeat_str} (#{rid}), but Windows Task Scheduler "
                "did not accept it. It will only ring while Bujji is running."
            )
        return f"Got it! I'll remind you to {message} at {fire_str}{repeat_str}. (#{rid})"

    return handler


# Backward-compat alias
def make_reminder_handler(store: ReminderStore):
    """Backward-compatible alias -- use make_schedule_handler for new code."""
    return make_schedule_handler(store)
