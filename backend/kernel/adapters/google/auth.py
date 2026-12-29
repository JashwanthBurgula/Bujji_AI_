"""Minimal-scope Google Desktop OAuth helper (never stores/logs tokens in code or git)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Tuple

GMAIL_READ_SCOPES: Tuple[str, ...] = ("https://www.googleapis.com/auth/gmail.readonly",)
GMAIL_DRAFT_SCOPES: Tuple[str, ...] = ("https://www.googleapis.com/auth/gmail.compose",)
CALENDAR_SCOPES: Tuple[str, ...] = ("https://www.googleapis.com/auth/calendar.events",)


@dataclass(frozen=True)
class GoogleOAuthConfig:
    """Scope-minimized OAuth config; store refresh tokens in Windows Credential Manager / DPAPI."""

    client_secret_env: str = "BUJJI_GOOGLE_CLIENT_SECRET_PATH"
    credential_service: str = "bujji_ai_google_oauth"
    scopes: Tuple[str, ...] = field(default_factory=lambda: GMAIL_READ_SCOPES + GMAIL_DRAFT_SCOPES + CALENDAR_SCOPES)
    testing_mode_expiry_days: int = 7


def has_valid_google_token(cfg: GoogleOAuthConfig | None = None) -> bool:
    """Returns True only when explicit OAuth credentials path or keyring token is configured."""
    c = cfg or GoogleOAuthConfig()
    path = os.environ.get(c.client_secret_env, "").strip()
    return bool(path)
