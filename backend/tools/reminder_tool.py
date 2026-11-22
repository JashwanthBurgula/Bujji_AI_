"""
tools/reminder_tool.py -- Phase 6B: Natural language reminder parser.

Parses spoken phrases like:
  "Remind me at 7 PM to call mom"
  "Remind me in 30 minutes to drink water"
  "Set a daily reminder at 8 AM for morning briefing"
  "Set alarm for tomorrow 9 AM"
  "List my reminders"
  "Cancel reminder for call mom"

Returns make_reminder_handler(store) which produces a ToolRouter-compatible
handler (str -> str). The store is injected so it can write to the DB.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

logger = logging.getLogger("bujji.tools.reminder")


# ── Named time shortcuts ───────────────────────────────────────────────────────
_HOUR_MAP = {
    "midnight": (0,  0),
    "noon":     (12, 0),
    "morning":  (8,  0),
    "afternoon":(14, 0),
    "evening":  (18, 0),
    "night":    (20, 0),
}

# ── Patterns ───────────────────────────────────────────────────────────────────
_AMPM_RE    = re.compile(
    r"(?P<hour>\d{1,2})(?::(?P<min>\d{2}))?\s*(?P<ampm>am|pm|a\.m\.?|p\.m\.?)",
    re.IGNORECASE,
)
_24H_RE     = re.compile(r"\b(?P<hour>\d{1,2}):(?P<min>\d{2})\b")
_DELTA_RE   = re.compile(
    r"\bin\s+(?P<val>\d+)\s*(?P<unit>second|minute|hour|day|week)s?",
    re.IGNORECASE,
)
_TOMORROW_RE = re.compile(r"\btomorrow\b", re.IGNORECASE)
_DAILY_RE    = re.compile(r"\bdaily\b|\bevery\s+day\b", re.IGNORECASE)
_WEEKLY_RE   = re.compile(r"\bweekly\b|\bevery\s+week\b", re.IGNORECASE)
_HOURLY_RE   = re.compile(r"\bhourly\b|\bevery\s+hour\b", re.IGNORECASE)
_CANCEL_RE   = re.compile(
    r"\b(?:cancel|delete|remove|clear)\s+(?:the\s+)?reminder\b.{0,60}?(?:for|about)?\s*(?P<kw>.+)",
    re.IGNORECASE,
)
_TRIGGER_RE  = re.compile(
    r"\b(?:remind\s+me|set\s+(?:a\s+)?(?:reminder|alarm)|alarm)\b",
    re.IGNORECASE,
)
_LIST_RE     = re.compile(r"\b(?:list|show|what)\b.+\breminder", re.IGNORECASE)
_INTENT_RE   = re.compile(r"\b(?:to|for|that|:)\s+(?P<intent>.+)", re.IGNORECASE)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _parse_time(text: str) -> Optional[datetime]:
    """Extract a target UTC datetime from natural language text."""
    now = _utcnow()

    # "in 30 minutes", "in 2 hours"
    m = _DELTA_RE.search(text)
    if m:
        val  = int(m.group("val"))
        unit = m.group("unit").lower()
        deltas = {
            "second": timedelta(seconds=val),
            "minute": timedelta(minutes=val),
            "hour":   timedelta(hours=val),
            "day":    timedelta(days=val),
            "week":   timedelta(weeks=val),
        }
        return now + deltas.get(unit, timedelta(minutes=val))

    # "midnight", "noon", "morning", "evening" etc.
    text_lower = text.lower()
    for name, (h, mi) in _HOUR_MAP.items():
        if name in text_lower:
            target = now.replace(hour=h, minute=mi, second=0, microsecond=0)
            if target <= now:
                target += timedelta(days=1)
            if _TOMORROW_RE.search(text):
                target += timedelta(days=1)
            return target

    # "7 PM", "7:30 AM", "8pm"
    m = _AMPM_RE.search(text)
    if m:
        hour   = int(m.group("hour"))
        minute = int(m.group("min") or 0)
        ampm   = m.group("ampm").lower().replace(".", "")
        if ampm.startswith("p") and hour != 12:
            hour += 12
        elif ampm.startswith("a") and hour == 12:
            hour = 0
        target = now.replace(hour=hour % 24, minute=minute, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        if _TOMORROW_RE.search(text):
            target += timedelta(days=1)
        return target

    # "19:30", "08:00"
    m = _24H_RE.search(text)
    if m:
        hour   = int(m.group("hour"))
        minute = int(m.group("min"))
        target = now.replace(hour=hour % 24, minute=minute, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        if _TOMORROW_RE.search(text):
            target += timedelta(days=1)
        return target

    return None


def _parse_repeat(text: str) -> Optional[str]:
    """Detect repeat keywords. Returns 'hourly', 'daily', 'weekly', or None."""
    if _HOURLY_RE.search(text):
        return "hourly"
    if _DAILY_RE.search(text):
        return "daily"
    if _WEEKLY_RE.search(text):
        return "weekly"
    return None


def _parse_time_with_fallback(text: str) -> Optional[datetime]:
    """
    Extended time parser: tries _parse_time first.
    If no explicit time found but a repeat keyword is present,
    defaults first fire to now + one interval (so 'every hour to stretch'
    sets the first fire 1 hour from now without requiring a clock time).
    """
    t = _parse_time(text)
    if t is not None:
        return t
    now = _utcnow()
    if _HOURLY_RE.search(text):
        return now + timedelta(hours=1)
    if _DAILY_RE.search(text):
        return now + timedelta(days=1)
    if _WEEKLY_RE.search(text):
        return now + timedelta(weeks=1)
    return None


def _extract_intent(text: str) -> str:
    """Extract what the reminder is about.
    e.g. 'Remind me at 7 PM to call mom' -> 'call mom'
    """
    m = _INTENT_RE.search(text)
    if m:
        intent = m.group("intent").strip()
        # Strip trailing time expressions that leaked in
        intent = re.sub(r"\b(at|by)\s+\d.*$", "", intent, flags=re.IGNORECASE).strip()
        intent = re.sub(r"\b(tomorrow|today|tonight)\b.*$", "", intent, flags=re.IGNORECASE).strip()
        if len(intent) >= 3:
            return intent
    # Fallback: strip trigger phrase then clean up
    cleaned = _TRIGGER_RE.sub("", text).strip()
    cleaned = re.sub(r"\b(at|in|by|on)\s+\S+.*", "", cleaned, flags=re.IGNORECASE).strip()
    return cleaned or text[:80]


def make_reminder_handler(store) -> callable:
    """
    Returns a ToolRouter-compatible handler function (str -> str).
    The ReminderStore is injected at construction time via closure.
    """

    def handler(user_text: str) -> str:
        text = user_text.strip()

        # --- Cancel reminder ---
        m_cancel = _CANCEL_RE.search(text)
        if m_cancel:
            kw    = m_cancel.group("kw").strip()
            count = store.cancel_by_keyword(kw)
            if count:
                return f"Reminder cancelled. Removed {count} reminder(s) matching '{kw}'."
            return f"No active reminders found matching '{kw}'."

        # --- List reminders ---
        if _LIST_RE.search(text):
            items = store.list_active()
            if not items:
                return "You have no active reminders."
            lines = ["Your active reminders:"]
            for r in items:
                fire_time = r["remind_at"][:16].replace("T", " ")
                line = f"  #{r['id']}: {r['message']} — at {fire_time} UTC"
                if r["repeat"]:
                    line += f" (repeating {r['repeat']})"
                lines.append(line)
            return "\n".join(lines)

        # --- Set reminder ---
        if not _TRIGGER_RE.search(text):
            return "[reminder tool]: no trigger phrase found."

        target_time = _parse_time_with_fallback(text)
        if target_time is None:
            return (
                "I couldn't understand the time for that reminder. "
                "Try: 'Remind me at 7 PM to call mom' or 'Remind me in 30 minutes to drink water'."
            )

        repeat = _parse_repeat(text)
        intent = _extract_intent(text)

        rid = store.add(
            message   = intent,
            remind_at = target_time,
            language  = "en",
            repeat    = repeat,
        )

        fire_str   = target_time.strftime("%I:%M %p").lstrip("0")
        repeat_str = f" (repeating {repeat})" if repeat else ""
        return (
            f"Got it! I'll remind you to {intent} at {fire_str} UTC{repeat_str}. "
            f"(Reminder #{rid} saved.)"
        )

    return handler
