"""
backend.core.identity

IdentityManager provides a single, stable identity for the running Bujji instance
and (later) for multiple household members.

Design
------
- The IdentityManager exposes a stable UUID-based user_id derived deterministically
  from the chosen username. This guarantees the same user_id across restarts
  without requiring a database migration or files on disk.
- The default username is read from the BUJJI_DEFAULT_USER environment variable
  (recommended to be set in the project's .env). If not present, falls back to
  the OWNER_NAME from config.settings if available, otherwise to 'default'.

API
---
- current_user() -> str
    Return the current stable user_id (UUID string).

- set_current_user()

- get_user_profile() -> dict
    Return a small profile object containing username and user_id. Useful for
    RAG contexts, logs, and downstream services that need a human-readable name.

Notes
-----
- This module intentionally does not persist anything to disk. Stability is
  achieved by using uuid.uuid5 over a fixed namespace string.
- Later, when multi-user/family support is added, IdentityManager can be
  extended to look up users in a local database or keystore.
"""
from __future__ import annotations

import os
import uuid
from typing import Dict, Optional

try:
    # If available, prefer OWNER_NAME from project settings as a sane default
    from config.settings import settings
except Exception:
    settings = None


class IdentityManager:
    """Manage the currently active user identity for Bujji.

    The manager produces a deterministic UUIDv5 user_id for any username so
    that user_id is stable across process restarts without requiring persistence.

    Example
    -------
    >>> mgr = IdentityManager()
    >>> mgr.current_user()
    '7a1c3b9e-...'
    >>> mgr.set_current_user('Mom')
    '9f4b0d2c-...'
    >>> mgr.get_user_profile()
    {'username': 'Mom', 'user_id': '9f4b0d2c-...'}
    """

    def __init__(self, default_username: Optional[str] = None):
        # Determine the initial username priority: explicit arg -> env -> settings -> fallback
        env_user = os.environ.get("BUJJI_DEFAULT_USER")
        if default_username:
            self._username = default_username
        elif env_user:
            self._username = env_user
        elif settings is not None and getattr(settings, "OWNER_NAME", None):
            self._username = settings.OWNER_NAME
        else:
            self._username = "Jashwanth"

    # -- Public API -------------------------------------------------
    def current_user(self) -> str:
        """Return the stable user_id (UUID string) for the active username.

        The returned value is a canonical UUIDv5 derived from the username and
        a fixed "bujji" namespace. It is stable across restarts so it is safe
        to use as the MemoryService user id until a full multi-user system is
        added.
        """
        return self._compute_user_id(self._username)

    def set_current_user(self, username: str) -> str:
        """Set the active username and return the stable user_id for it.

        Args:
            username: human-friendly short name (e.g. "Jashwanth", "Mom").

        Returns:
            Stable UUID string for the username.
        """
        if not username or not isinstance(username, str):
            raise TypeError("username must be a non-empty string")
        self._username = username
        return self.current_user()

    def get_user_profile(self) -> Dict[str, str]:
        """Return a small profile for the current user.

        Fields:
            username: the human-friendly name
            user_id:  canonical stable UUID string
        """
        return {
            "username": self._username,
            "user_id": self.current_user(),
        }

    # -- Internal helpers ------------------------------------------
    @staticmethod
    def _compute_user_id(username: str) -> str:
        """Deterministically derive a UUID string from username.

        Uses uuid5 with a fixed namespace ('bujji://users') so the mapping
        remains stable across process restarts and independent of machine.
        """
        # Use a fixed URL-like namespace to avoid collisions and keep deterministic
        namespace = uuid.uuid5(uuid.NAMESPACE_URL, "https://bujji.local/users")
        return str(uuid.uuid5(namespace, username))


# Module-level singleton for convenience; other modules may import and reuse this.
_identity_manager = IdentityManager()


def get_identity_manager() -> IdentityManager:
    """Return the singleton IdentityManager instance for the process."""
    return _identity_manager


# Backwards-compatible convenience functions
def current_user() -> str:
    return _identity_manager.current_user()


def set_current_user(username: str) -> str:
    return _identity_manager.set_current_user(username)


def get_user_profile() -> Dict[str, str]:
    return _identity_manager.get_user_profile()
