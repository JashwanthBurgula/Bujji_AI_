"""REST-backed Google Workspace client using httpx + DPAPITokenStore (no googleapiclient bloat)."""

from __future__ import annotations

import base64
from email.message import EmailMessage
from typing import Any, Dict, List, Optional

import httpx

from kernel.adapters.google.token_store import DPAPITokenStore

GMAIL_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
CALENDAR_BASE = "https://www.googleapis.com/calendar/v3/calendars/primary"
DOCS_BASE = "https://docs.googleapis.com/v1/documents"
SHEETS_BASE = "https://sheets.googleapis.com/v4/spreadsheets"


class GoogleWorkspaceRESTClient:
    """Thin authenticated REST client for Gmail, Calendar, Docs, and Sheets."""

    def __init__(
        self,
        *,
        token_store: Optional[DPAPITokenStore] = None,
        http_client: Optional[httpx.Client] = None,
        timeout_s: float = 15.0,
    ) -> None:
        self.token_store = token_store or DPAPITokenStore()
        self._http = http_client or httpx.Client(timeout=timeout_s)

    def _auth_headers(self) -> Dict[str, str]:
        tokens = self.token_store.load()
        access_token = str((tokens or {}).get("access_token") or "").strip()
        if not access_token:
            raise PermissionError("Google OAuth access token not configured in DPAPI token store.")
        return {"Authorization": f"Bearer {access_token}"}

    # ── Gmail ─────────────────────────────────────────────────────────────────

    def gmail_search(self, query: str, *, max_results: int = 5) -> List[Dict[str, str]]:
        r = self._http.get(
            f"{GMAIL_BASE}/messages",
            headers=self._auth_headers(),
            params={"q": query, "maxResults": max_results},
        )
        r.raise_for_status()
        rows = r.json().get("messages") or []
        return [{"id": str(m.get("id", "")), "sender": "", "subject": ""} for m in rows]

    def gmail_read_text(self, message_id: str) -> str:
        r = self._http.get(f"{GMAIL_BASE}/messages/{message_id}", headers=self._auth_headers(), params={"format": "full"})
        r.raise_for_status()
        data = r.json()
        snippet = str(data.get("snippet") or "")
        headers = {
            str(h.get("name", "")).lower(): str(h.get("value", ""))
            for h in (data.get("payload", {}).get("headers") or [])
        }
        prefix = "\n".join(p for p in (f"From: {headers['from']}" if "from" in headers else "", f"Subject: {headers['subject']}" if "subject" in headers else "") if p)
        return f"{prefix}\n{snippet}".strip()

    def gmail_create_draft(self, *, to: str, subject: str, body: str) -> str:
        msg = EmailMessage()
        msg["To"] = to
        msg["Subject"] = subject
        msg.set_content(body)
        encoded = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
        r = self._http.post(
            f"{GMAIL_BASE}/drafts",
            headers=self._auth_headers(),
            json={"message": {"raw": encoded}},
        )
        r.raise_for_status()
        return str(r.json().get("id") or "")

    def gmail_send_raw(self, *, to: str, subject: str, body: str, idempotency_key: str) -> Dict[str, Any]:
        """Low-level send — MUST only be invoked via OutboxSender after Orb click approval."""
        msg = EmailMessage()
        msg["To"] = to
        msg["Subject"] = subject
        msg["X-Bujji-Idempotency-Key"] = idempotency_key
        msg.set_content(body)
        encoded = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
        r = self._http.post(
            f"{GMAIL_BASE}/messages/send",
            headers=self._auth_headers(),
            json={"raw": encoded},
        )
        r.raise_for_status()
        mid = str(r.json().get("id") or "")
        return {"message_id": mid, "sent_verified": bool(mid)}

    # ── Calendar ──────────────────────────────────────────────────────────────

    def calendar_list(self, *, max_results: int = 10) -> List[Dict[str, str]]:
        r = self._http.get(
            f"{CALENDAR_BASE}/events",
            headers=self._auth_headers(),
            params={"maxResults": max_results, "singleEvents": "true"},
        )
        r.raise_for_status()
        return [
            {
                "id": str(ev.get("id", "")),
                "summary": str(ev.get("summary", "")),
                "start": str((ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date") or ""),
            }
            for ev in (r.json().get("items") or [])
        ]

    def calendar_create(self, *, title: str, start_iso: str, end_iso: str) -> str:
        r = self._http.post(
            f"{CALENDAR_BASE}/events",
            headers=self._auth_headers(),
            json={"summary": title, "start": {"dateTime": start_iso}, "end": {"dateTime": end_iso}},
        )
        r.raise_for_status()
        return str(r.json().get("id") or "")

    # ── Docs & Sheets ─────────────────────────────────────────────────────────

    def docs_create(self, *, title: str) -> str:
        r = self._http.post(DOCS_BASE, headers=self._auth_headers(), json={"title": title})
        r.raise_for_status()
        return str(r.json().get("documentId") or "")

    def sheets_append(self, *, sheet_id: str, cell_range: str, values: List[str]) -> str:
        r = self._http.post(
            f"{SHEETS_BASE}/{sheet_id}/values/{cell_range}:append",
            headers=self._auth_headers(),
            params={"valueInputOption": "USER_ENTERED"},
            json={"values": [values]},
        )
        r.raise_for_status()
        return str((r.json().get("updates") or {}).get("updatedRange") or "")
