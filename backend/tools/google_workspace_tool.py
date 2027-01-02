"""Live Google Workspace voice tool (Gmail read/draft + Calendar list).

Security guarantees:
  - Read-only inbox summaries pass through QuarantinedReader (zero tools; injection-safe).
  - 'Draft' creates a Gmail Draft ONLY — NEVER sends an email from voice alone.
  - 'Send email' is refused here (HIGH_IMPACT requires Orb click approval).
  - Zero tokens or full email bodies ever logged.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional

logger = logging.getLogger("bujji.tools.google_workspace")

GOOGLE_WORKSPACE_KEYWORDS = [
    r"\b(?:check|read|show|get|list|any|latest|recent|new)\b.*\b(?:e-?mails?|mails?|inbox|gmail)\b",
    r"\b(?:my\s+)?(?:e-?mails?|inbox|gmail)\b",
    r"\b(?:what'?s|what\s+is|check|show|list|get)\b.*\b(?:calendar|meetings?|events?|schedule)\b",
    r"\b(?:upcoming\s+(?:events?|meetings?)|on\s+my\s+calendar)\b",
    r"\bdraft\s+(?:an?\s+)?(?:e-?mail|mail|reply)\b",
    r"\bsend\s+(?:an?\s+)?(?:e-?mail|mail)\b",
]

_DRAFT_INTENT_RE = re.compile(r"\bdraft\s+(?:an?\s+)?(?:e-?mail|mail|reply)\b", re.IGNORECASE)
_DRAFT_RE = re.compile(
    r"draft\s+(?:an?\s+)?(?:e-?mail|mail|reply)\s+(?:to\s+)?(?P<to>[^\s]+@[^\s]+)(?:\s+(?:subject\s+(?P<subj>.+?)\s+)?(?:saying|body|about|that)\s+(?P<body>.+))?$",
    re.IGNORECASE,
)
_SEND_RE = re.compile(r"\bsend\s+(?:an?\s+)?(?:e-?mail|mail)\b", re.IGNORECASE)
_CAL_RE = re.compile(r"\b(?:calendar|meetings?|events?|schedule)\b", re.IGNORECASE)
_MAIL_RE = re.compile(r"\b(?:e-?mails?|mails?|inbox|gmail)\b", re.IGNORECASE)


def _default_client() -> Any:
    from kernel.adapters.google.live_rest import GoogleWorkspaceRESTClient

    return GoogleWorkspaceRESTClient()


def google_workspace_handler(user_text: str, *, client: Optional[Any] = None) -> Optional[str]:
    """Handle Gmail read/draft and Calendar list voice commands safely."""
    text = (user_text or "").strip()
    if not text:
        return None

    # Never send emails from voice alone — HIGH_IMPACT requires Orb click approval.
    if _SEND_RE.search(text) and not re.search(r"\bdraft\b", text, re.IGNORECASE):
        return "Sending emails requires clicking Approve on the Orb for safety. Say 'draft an email to...' and I'll prepare a safe draft first."

    # Let explicit app/site launches ("open gmail", "open calendar") fall through to the launcher.
    if re.search(r"\b(?:open|launch|go\s+to)\s+(?:the\s+)?(?:gmail|google\s+calendar|calendar)\b", text, re.IGNORECASE):
        if not re.search(r"\b(?:check|read|show|list|latest|recent|new|draft|send|what'?s|what\s+is|upcoming)\b", text, re.IGNORECASE):
            return None

    # 1. Draft email (SAFE — never sends, and NEVER falls through to reading inbox)
    if _DRAFT_INTENT_RE.search(text):
        draft_m = _DRAFT_RE.search(text)
        if not draft_m:
            return "I heard you want to draft an email, but I need the exact email address. Please type or say it like: draft an email to name@gmail.com saying hello."
        to_addr = (draft_m.group("to") or "").strip().rstrip(".,;")
        subject = (draft_m.group("subj") or "Follow up").strip()
        body = (draft_m.group("body") or "Hi, following up on this.").strip()
        try:
            cli = client or _default_client()
            draft_id = cli.gmail_create_draft(to=to_addr, subject=subject, body=body)
            logger.info("[GoogleWorkspace] Created draft id=%s (not sent)", draft_id[:12] if draft_id else "")
            return f"Saved a draft email to {to_addr} in your Gmail Drafts. It has not been sent."
        except PermissionError:
            return "Google Mail is not connected yet. Run the quick OAuth login command to connect it."
        except Exception as exc:
            logger.warning("[GoogleWorkspace] Draft creation failed: %s", type(exc).__name__)
            if "401" in str(exc):
                return "Your Google login has expired. Please run the quick OAuth login command again."
            return "I couldn't save that Gmail draft right now."

    # 2. Calendar upcoming events (SAFE read-only)
    if _CAL_RE.search(text) and not _MAIL_RE.search(text):
        try:
            cli = client or _default_client()
            events = cli.calendar_list(max_results=5)
            if not events:
                return "You have no upcoming events on your Google Calendar."
            items = []
            for ev in events[:3]:
                title = str(ev.get("summary") or "Untitled event").strip()
                when = str(ev.get("start") or "").strip()
                if when:
                    items.append(f"{title} ({when[:10]})")
                else:
                    items.append(title)
            return "Your upcoming calendar events are: " + "; ".join(items) + "."
        except PermissionError:
            return "Google Calendar is not connected yet. Run the quick OAuth login command to connect it."
        except Exception as exc:
            logger.warning("[GoogleWorkspace] Calendar read failed: %s", type(exc).__name__)
            if "401" in str(exc):
                return "Your Google login has expired. Please run the quick OAuth login command again."
            return "I couldn't check your Google Calendar right now."

    # 3. Gmail latest inbox summary (SAFE read-only through QuarantinedReader)
    if _MAIL_RE.search(text):
        try:
            from kernel.orchestrator.reader import QuarantinedReader

            cli = client or _default_client()
            reader = QuarantinedReader()
            msgs = cli.gmail_search("in:inbox", max_results=3)
            if not msgs:
                return "Your Gmail inbox has no recent messages."
            summaries = []
            for m in msgs[:3]:
                mid = str(m.get("id") or "").strip()
                if not mid:
                    continue
                raw = cli.gmail_read_text(mid)
                ext = reader.extract(raw, source="reader")
                sender = ext.sender.data if ext.sender else "unknown sender"
                subj_m = re.search(r"(?im)^subject:\s*(.+)$", raw)
                subj = subj_m.group(1).strip()[:70] if subj_m else ext.summary_untrusted[:60]
                if ext.injection_flagged:
                    summaries.append(f"From {sender} (flagged suspicious text ignored)")
                else:
                    summaries.append(f"From {sender}: {subj}")
            if not summaries:
                return "I found recent emails, but couldn't read their headers."
            return f"Your latest {len(summaries)} emails: " + " | ".join(summaries)
        except PermissionError:
            return "Google Mail is not connected yet. Run the quick OAuth login command to connect it."
        except Exception as exc:
            logger.warning("[GoogleWorkspace] Gmail read failed: %s", type(exc).__name__)
            if "401" in str(exc):
                return "Your Google login has expired. Please run the quick OAuth login command again."
            return "I couldn't check your Gmail inbox right now."

    return None
