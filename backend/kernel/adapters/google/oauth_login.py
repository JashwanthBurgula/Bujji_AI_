"""One-time Google Desktop OAuth 2.0 + PKCE (S256) login CLI storing tokens via Windows DPAPI.

Usage:
  python -m kernel.adapters.google.oauth_login --client-secrets path/to/client_secret.json
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import http.server
import json
import secrets
import sys
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Dict, Optional, Tuple

import httpx

from kernel.adapters.google.auth import CALENDAR_SCOPES, GMAIL_DRAFT_SCOPES, GMAIL_READ_SCOPES
from kernel.adapters.google.token_store import DPAPITokenStore

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
DOCS_SCOPE = ("https://www.googleapis.com/auth/documents",)
SHEETS_SCOPE = ("https://www.googleapis.com/auth/spreadsheets",)


def generate_pkce_pair() -> Tuple[str, str]:
    """Generate RFC 7636 PKCE (code_verifier, S256 code_challenge)."""
    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_auth_url(
    *,
    client_id: str,
    redirect_uri: str,
    scopes: Tuple[str, ...],
    state: str,
    code_challenge: str,
) -> str:
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scopes),
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    return f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}"


def verify_oauth_state(expected: str, received: Optional[str]) -> bool:
    if not expected or not received:
        return False
    return hmac.compare_digest(expected.encode("utf-8"), received.encode("utf-8"))


def exchange_code_for_tokens(
    *,
    client_id: str,
    client_secret: str,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    http_client: Optional[httpx.Client] = None,
) -> Dict[str, object]:
    client = http_client or httpx.Client(timeout=20.0)
    resp = client.post(
        GOOGLE_TOKEN_URL,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "code_verifier": code_verifier,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
    )
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict) or not data.get("access_token"):
        raise ValueError("Token endpoint response missing access_token.")
    if "expires_in" in data and "expires_at" not in data:
        try:
            data["expires_at"] = time.time() + int(data["expires_in"])
        except (TypeError, ValueError):
            pass
    return data


def refresh_access_token(
    *,
    client_id: str,
    client_secret: str,
    refresh_token: str,
    token_uri: str = GOOGLE_TOKEN_URL,
    http_client: Optional[httpx.Client] = None,
) -> Dict[str, object]:
    """Exchange a valid refresh_token for a new short-lived access_token."""
    client = http_client or httpx.Client(timeout=20.0)
    resp = client.post(
        token_uri or GOOGLE_TOKEN_URL,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
    )
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict) or not data.get("access_token"):
        raise ValueError("Refresh token response missing access_token.")
    if "expires_in" in data:
        try:
            data["expires_at"] = time.time() + int(data["expires_in"])
        except (TypeError, ValueError):
            pass
    return data


def _load_desktop_client_secrets(path: Path) -> Tuple[str, str]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    block = raw.get("installed") or raw.get("web") or raw
    client_id = str(block.get("client_id") or "").strip()
    client_secret = str(block.get("client_secret") or "").strip()
    if not client_id:
        raise ValueError("client_secret JSON missing client_id.")
    return client_id, client_secret


def run_interactive_login(client_secrets_path: Path, *, token_store: Optional[DPAPITokenStore] = None) -> int:
    client_id, client_secret = _load_desktop_client_secrets(client_secrets_path)
    verifier, challenge = generate_pkce_pair()
    state = secrets.token_urlsafe(32)
    scopes = GMAIL_READ_SCOPES + GMAIL_DRAFT_SCOPES + CALENDAR_SCOPES + DOCS_SCOPE + SHEETS_SCOPE
    captured: Dict[str, Optional[str]] = {"code": None, "state": None, "error": None}
    done = threading.Event()

    class _CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            captured["code"] = (qs.get("code") or [None])[0]
            captured["state"] = (qs.get("state") or [None])[0]
            captured["error"] = (qs.get("error") or [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Bujji Google OAuth complete. You can close this browser tab.")
            done.set()

        def log_message(self, _fmt: str, *_args: object) -> None:
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), _CallbackHandler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/callback"
    url = build_auth_url(
        client_id=client_id,
        redirect_uri=redirect_uri,
        scopes=scopes,
        state=state,
        code_challenge=challenge,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f"Opening browser for Google OAuth consent (loopback port {port})...")
    webbrowser.open(url)
    ok = done.wait(timeout=180.0)
    server.shutdown()
    server.server_close()

    if not ok or captured["error"] or not captured["code"]:
        print(f"OAuth aborted or failed: {captured['error'] or 'timeout'}")
        return 1
    if not verify_oauth_state(state, captured["state"]):
        print("OAuth CSRF state verification failed.")
        return 1

    tokens = exchange_code_for_tokens(
        client_id=client_id,
        client_secret=client_secret,
        code=str(captured["code"]),
        code_verifier=verifier,
        redirect_uri=redirect_uri,
    )
    tokens["client_id"] = client_id
    tokens["client_secret"] = client_secret
    tokens["token_uri"] = GOOGLE_TOKEN_URL
    store = token_store or DPAPITokenStore()
    store.save(tokens)
    print("Google OAuth tokens encrypted and saved via Windows DPAPI (never printed or committed).")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Bujji Google Workspace OAuth 2.0 + PKCE login (DPAPI storage).")
    parser.add_argument("--client-secrets", required=True, help="Path to Google Cloud Desktop OAuth JSON file.")
    args = parser.parse_args()
    return run_interactive_login(Path(args.client_secrets))


if __name__ == "__main__":
    sys.exit(main())
