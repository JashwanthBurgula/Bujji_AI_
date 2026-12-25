"""
tts/reply_cache.py -- Thread-safe LRU WAV cache for common spoken replies.

Keyed by (normalized_text, language, engine_name) so switching BUJJI_TTS_EN
(edge <-> xtts) never serves stale audio from the wrong voice. Zero disk writes,
zero PII persistence, sub-millisecond cache hits for repeated replies.
"""

from __future__ import annotations

import re
import threading
from collections import OrderedDict
from typing import Optional

_WS_RE = re.compile(r"\s+")


def _normalize_key_text(text: str) -> str:
    return _WS_RE.sub(" ", (text or "").strip().lower())


class ReplyAudioCache:
    """In-memory bounded LRU cache for synthesized WAV bytes."""

    def __init__(self, max_entries: int = 64, max_chars: int = 160) -> None:
        self.max_entries = max(4, int(max_entries))
        self.max_chars = max(20, int(max_chars))
        self._lock = threading.Lock()
        self._store: OrderedDict[tuple[str, str, str], bytes] = OrderedDict()
        self.hits = 0
        self.misses = 0

    def _make_key(self, text: str, language: str, engine: str) -> Optional[tuple[str, str, str]]:
        norm = _normalize_key_text(text)
        if not norm or len(norm) > self.max_chars:
            return None
        return (norm, (language or "en").strip().lower(), (engine or "default").strip().lower())

    def get(self, text: str, language: str = "en", engine: str = "default") -> Optional[bytes]:
        key = self._make_key(text, language, engine)
        if key is None:
            return None
        with self._lock:
            wav = self._store.get(key)
            if wav is None:
                self.misses += 1
                return None
            self._store.move_to_end(key)
            self.hits += 1
            return wav

    def put(self, text: str, wav_bytes: bytes, language: str = "en", engine: str = "default") -> None:
        if not wav_bytes:
            return
        key = self._make_key(text, language, engine)
        if key is None:
            return
        with self._lock:
            self._store[key] = wav_bytes
            self._store.move_to_end(key)
            while len(self._store) > self.max_entries:
                self._store.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()
            self.hits = 0
            self.misses = 0

    @property
    def size(self) -> int:
        with self._lock:
            return len(self._store)
