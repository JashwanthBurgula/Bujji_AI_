"""Windows DPAPI-encrypted OAuth token store (no plaintext tokens on disk, zero secrets in logs)."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger("bujji.kernel.google.token_store")


def default_token_file() -> Path:
    return Path(__file__).resolve().parents[4] / "data" / "google_oauth.dpapi"


class DPAPITokenStore:
    """Encrypts/decrypts OAuth token JSON using Windows CryptProtectData/CryptUnprotectData."""

    def __init__(self, path: Optional[Path | str] = None) -> None:
        self.path = Path(path) if path else default_token_file()

    def save(self, token_payload: Dict[str, Any]) -> None:
        raw = json.dumps(token_payload, separators=(",", ":")).encode("utf-8")
        if sys.platform != "win32":
            raise RuntimeError("DPAPITokenStore requires Windows win32crypt.")
        import win32crypt  # type: ignore[import-untyped]

        encrypted = win32crypt.CryptProtectData(raw, "BujjiGoogleOAuth", None, None, None, 0)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(encrypted)
        logger.info("[GoogleOAuth] Saved DPAPI-encrypted token store (%d bytes).", len(encrypted))

    def load(self) -> Optional[Dict[str, Any]]:
        if not self.path.exists():
            return None
        if sys.platform != "win32":
            raise RuntimeError("DPAPITokenStore requires Windows win32crypt.")
        import win32crypt  # type: ignore[import-untyped]

        try:
            encrypted = self.path.read_bytes()
            _desc, decrypted = win32crypt.CryptUnprotectData(encrypted, None, None, None, 0)
            data = json.loads(decrypted.decode("utf-8"))
            return data if isinstance(data, dict) else None
        except Exception as exc:
            logger.error("[GoogleOAuth] Failed to decrypt token store (%s).", type(exc).__name__)
            return None

    def delete(self) -> bool:
        if self.path.exists():
            self.path.unlink()
            return True
        return False
