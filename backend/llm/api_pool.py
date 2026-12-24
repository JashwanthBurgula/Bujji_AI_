"""
api_pool.py -- Multi-Key Load Balancer & Provider Fallback Pool for Bujji AI.

Solves the concurrent multi-user bottleneck:
- Distributes requests across a pool of API keys (GEMINI_API_KEYS="k1,k2,k3" or GEMINI_API_KEY_1, _2...)
- Auto-detects 429 ResourceExhausted / RateLimit and marks key on cooldown (60s)
- Rotates to next healthy key seamlessly without user interruption
- Never exposes raw keys in logs (masks all keys as AIzaSy...xxxx)
- Enables 10-50 simultaneous users to operate on free/standard tiers without rate limit drops.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


class APIKeyEntry:
    def __init__(self, key: str, provider: str = "gemini"):
        self.key: str = key.strip()
        self.provider: str = provider
        self.cooldown_until: float = 0.0
        self.total_requests: int = 0
        self.failed_requests: int = 0

    @property
    def is_available(self) -> bool:
        return time.time() >= self.cooldown_until

    @property
    def masked_key(self) -> str:
        if len(self.key) <= 8:
            return "***"
        return f"{self.key[:6]}...{self.key[-4:]}"

    def mark_rate_limited(self, cooldown_seconds: float = 60.0) -> None:
        self.cooldown_until = time.time() + cooldown_seconds
        self.failed_requests += 1
        logger.warning(
            "[API POOL] Key %s rate-limited (429). Placed on cooldown for %.0fs.",
            self.masked_key,
            cooldown_seconds,
        )

    def mark_success(self) -> None:
        self.total_requests += 1


class MultiKeyPool:
    """Thread-safe key pool with round-robin distribution and auto-failover."""

    def __init__(self, provider: str = "gemini"):
        self.provider = provider
        self._entries: List[APIKeyEntry] = []
        self._index: int = 0
        self._lock = threading.RLock()
        self._reload_keys()

    def _reload_keys_unlocked(self) -> None:
        """Load available keys from environment variables (caller must hold self._lock)."""
        raw_keys: List[str] = []

        # 1. Comma-separated list: GEMINI_API_KEYS="key1,key2,key3"
        csv_keys = os.getenv("GEMINI_API_KEYS", "")
        if csv_keys:
            raw_keys.extend([k.strip() for k in csv_keys.split(",") if k.strip()])

        # 2. Numbered environment keys: GEMINI_API_KEY_1, GEMINI_API_KEY_2...
        for i in range(1, 20):
            k = os.getenv(f"GEMINI_API_KEY_{i}", "").strip()
            if k and k not in raw_keys:
                raw_keys.append(k)

        # 3. Standard fallback key: GEMINI_API_KEY
        std_key = os.getenv("GEMINI_API_KEY", "").strip()
        if std_key and std_key not in raw_keys:
            raw_keys.append(std_key)

        self._entries = [APIKeyEntry(k, provider=self.provider) for k in raw_keys if k]

        logger.info(
            "[API POOL] Initialized pool for %s with %d active keys.",
            self.provider,
            len(self._entries),
        )

    def _reload_keys(self) -> None:
        """Loads all available keys from environment variables."""
        with self._lock:
            self._reload_keys_unlocked()

    @property
    def pool_size(self) -> int:
        return len(self._entries)

    def get_key(self) -> Optional[APIKeyEntry]:
        """Returns the next healthy key in round-robin sequence."""
        with self._lock:
            if not self._entries:
                self._reload_keys_unlocked()
            if not self._entries:
                return None

            now = time.time()
            total = len(self._entries)

            # Try round-robin search for an available key
            for offset in range(total):
                idx = (self._index + offset) % total
                entry = self._entries[idx]
                if entry.is_available:
                    self._index = (idx + 1) % total
                    return entry

            # If all keys are on cooldown, pick the one that expires soonest
            soonest_entry = min(self._entries, key=lambda e: e.cooldown_until)
            wait_s = max(0.0, soonest_entry.cooldown_until - now)
            logger.warning(
                "[API POOL] All %d keys on cooldown. Earliest key %s available in %.1fs.",
                total,
                soonest_entry.masked_key,
                wait_s,
            )
            return soonest_entry

    def report_rate_limit(self, key_str: str, cooldown_s: float = 60.0) -> None:
        """Notifies pool that a key received 429."""
        with self._lock:
            for entry in self._entries:
                if entry.key == key_str:
                    entry.mark_rate_limited(cooldown_s)
                    break

    def report_success(self, key_str: str) -> None:
        """Notifies pool that a request succeeded."""
        with self._lock:
            for entry in self._entries:
                if entry.key == key_str:
                    entry.mark_success()
                    break


# Global singleton instance for Gemini
_gemini_pool: Optional[MultiKeyPool] = None
_pool_lock = threading.Lock()


def get_gemini_pool() -> MultiKeyPool:
    global _gemini_pool
    if _gemini_pool is None:
        with _pool_lock:
            if _gemini_pool is None:
                _gemini_pool = MultiKeyPool(provider="gemini")
    return _gemini_pool
