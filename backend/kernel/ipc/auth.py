"""Per-launch CSPRNG bearer token generation and constant-time verification."""

from __future__ import annotations

import hmac
import os
import secrets
from pathlib import Path
from typing import Optional


def generate_ipc_token() -> str:
    """Generate a 256-bit URL-safe bearer token (never log the return value)."""
    return secrets.token_urlsafe(32)


def verify_token(expected: str, provided: Optional[str]) -> bool:
    """Constant-time token comparison failing closed on empty/missing tokens."""
    if not expected or not provided:
        return False
    return hmac.compare_digest(expected.encode("utf-8"), provided.encode("utf-8"))


def load_or_create_token(env_var: str = "BUJJI_KERNEL_TOKEN", token_file: Optional[Path] = None) -> str:
    """Read token from env or token_file, else generate a fresh per-launch token."""
    env_val = os.environ.get(env_var, "").strip()
    if env_val:
        return env_val
    if token_file is not None and token_file.exists():
        val = token_file.read_text(encoding="utf-8").strip()
        if val:
            return val
    return generate_ipc_token()
