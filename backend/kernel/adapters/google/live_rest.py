"""REST-backed Google Workspace client using httpx + DPAPITokenStore (no googleapiclient bloat)."""

from __future__ import annotations

import base64
import logging
import threading
import time
from email.message import EmailMessage
from typing import Any, Dict, List, Optional

import httpx

from kernel.adapters.google.oauth_login import GOOGLE_TOKEN_URL, refresh_access_token
from kernel.adapters.google.token_store import DPAPITokenStore

logger = logging.getLogger("bujji.kernel.google.live_rest")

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
        self._refresh_lock = threading.Lock()

    def _try_refresh_tokens(self, tokens: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        refresh_tok = str(tokens.get("refresh_token") or "").strip()
        client_id = str(tokens.get("client_id") or "").strip()
        client_secret = str(tokens.get("client_secret") or "").strip()
        token_uri = str(tokens.get("token_uri") or GOOGLE_TOKEN_URL).strip()
        if not (refresh_tok and client_id and client_secret):
            return None
        refreshed = refresh_access_token(
            client_id=client_id,
            client_secret=client_secret,
            refresh_token=refresh_tok,
            token_uri=token_uri,
            http_client=self._http,
        )
        merged = dict(tokens)
        merged.update(refreshed)
        # Preserve original refresh_token when Google omits it in refresh response.
        if not merged.get("refresh_token"):
            merged["refresh_token"] = refresh_tok
        self.token_store.save(merged)
        logger.info("[GoogleOAuth] Refreshed short-lived access_token automatically.")
        return merged

    def _auth_headers(self, *, force_refresh: bool = False) -> Dict[str, str]:
        with self._refresh_lock:
            tokens = self.token_store.load()
            if not tokens:
                raise PermissionError("Google OAuth access token not configured in DPAPI token store.")
            exp = tokens.get("expires_at")
            is_expiring = False
            if exp is not None:
                try:
                    is_expiring = time.time() >= float(exp) - 60.0
                except (TypeError, ValueError):
                    is_expiring = False
            if force_refresh or is_expiring or not str(tokens.get("access_token") or "").strip():
                refreshed = self._try_refresh_tokens(tokens)
                if refreshed:
                    tokens = refreshed
            access_token = str(tokens.get("access_token") or "").strip()
            if not access_token:
                raise PermissionError("Google OAuth access token not configured in DPAPI token store.")
            return {"Authorization": f"Bearer {access_token}"}

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        r = self._http.request(method, url, headers=self._auth_headers(), **kwargs)
        if r.status_code == 401:
            try:
                retry_headers = self._auth_headers(force_refresh=True)
            except Exception:
                r.raise_for_status()
                return r
            r = self._http.request(method, url, headers=retry_headers, **kwargs)
        r.raise_for_status()
        return r

    # ── Gmail ─────────────────────────────────────────────────────────────────

    def gmail_search(self, query: str, *, max_results: int = 5) -> List[Dict[str, str]]:
        r = self._request("GET", f"{GMAIL_BASE}/messages", params={"q": query, "maxResults": max_results})
        rows = r.json().get("messages") or []
        return [{"id": str(m.get("id", "")), "sender": "", "subject": ""} for m in rows]

    def gmail_read_text(self, message_id: str) -> str:
        r = self._request("GET", f"{GMAIL_BASE}/messages/{message_id}", params={"format": "full"})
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
        r = self._request("POST", f"{GMAIL_BASE}/drafts", json={"message": {"raw": encoded}})
        return str(r.json().get("id") or "")

    def gmail_send_raw(self, *, to: str, subject: str, body: str, idempotency_key: str) -> Dict[str, Any]:
        """Low-level send — MUST only be invoked via OutboxSender after Orb click approval."""
        msg = EmailMessage()
        msg["To"] = to
        msg["Subject"] = subject
        msg["X-Bujji-Idempotency-Key"] = idempotency_key
        msg.set_content(body)
        encoded = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
        r = self._request("POST", f"{GMAIL_BASE}/messages/send", json={"raw": encoded})
        mid = str(r.json().get("id") or "")
        return {"message_id": mid, "sent_verified": bool(mid)}

    # ── Calendar ──────────────────────────────────────────────────────────────

    def calendar_list(self, *, max_results: int = 10) -> List[Dict[str, str]]:
        r = self._request("GET", f"{CALENDAR_BASE}/events", params={"maxResults": max_results, "singleEvents": "true"})
        return [
            {
                "id": str(ev.get("id", "")),
                "summary": str(ev.get("summary", "")),
                "start": str((ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date") or ""),
            }
            for ev in (r.json().get("items") or [])
        ]

    def calendar_create(self, *, title: str, start_iso: str, end_iso: str) -> str:
        r = self._request(
            "POST",
            f"{CALENDAR_BASE}/events",
            json={"summary": title, "start": {"dateTime": start_iso}, "end": {"dateTime": end_iso}},
        )
        return str(r.json().get("id") or "")

    # ── Docs & Sheets ─────────────────────────────────────────────────────────

    def docs_create(self, *, title: str) -> str:
        r = self._request("POST", DOCS_BASE, json={"title": title})
        return str(r.json().get("documentId") or "")

    def sheets_append(self, *, sheet_id: str, cell_range: str, values: List[str]) -> str:
        r = self._request(
            "POST",
            f"{SHEETS_BASE}/{sheet_id}/values/{cell_range}:append",
            params={"valueInputOption": "USER_ENTERED"},
            json={"values": [values]},
        )
        return str((r.json().get("updates") or {}).get("updatedRange") or "")
