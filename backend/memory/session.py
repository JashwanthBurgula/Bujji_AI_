"""
memory/session.py — Phase 4: In-memory session conversation history.

Design goals
------------
1. Keep the N most recent exchanges (user + assistant pairs) in full.
   Older exchanges are handed to ContextSummariser, which compresses
   them into a paragraph injected as extra_context — not as message history.

2. Respect num_ctx=2048 token budget.
   A 7B model with 2048-token context has roughly:
     - System prompt:  ~300 tokens
     - Language directive: ~20 tokens
     - Tool grounding:  ~100 tokens (when active)
     - Remaining for history: ~1600 tokens
   Each exchange (user + assistant) averages 150-400 tokens for short
   conversational turns → safe limit is 4-6 exchanges (default: 5).

3. Thread-safe reads for future Phase 5 async usage.

4. Persistence hook: save_to_disk() / load_from_disk() stubs are provided
   so Phase 6 can serialise sessions to SQLite without touching this API.

Usage
-----
    session = SessionMemory(max_exchanges=5)

    # After each voice turn:
    session.add_turn(user_text="What time is it?",
                     assistant_text="It's 6:30 PM.",
                     language="en",
                     tool_name="datetime")

    # Feed into LLM every turn:
    history = session.get_history()          # list[dict]
    summary = session.get_overflow_summary() # str | None (for extra_context)
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)


# ── Data model ──────────────────────────────────────────────────────────────

@dataclass
class ConversationTurn:
    """One complete exchange: user spoke, Bujji replied."""
    user_text:       str
    assistant_text:  str
    language:        str   = "en"          # "en" or "te"
    tool_name:       Optional[str] = None  # tool used in this turn, if any
    timestamp:       str   = field(default_factory=lambda: datetime.now().isoformat())

    def to_messages(self) -> list[dict]:
        """Convert to OpenAI-style role/content dicts for the LLM."""
        return [
            {"role": "user",      "content": self.user_text},
            {"role": "assistant", "content": self.assistant_text},
        ]

    def to_text(self) -> str:
        """Plain-text representation (for summarisation)."""
        tool_note = f" [via {self.tool_name}]" if self.tool_name else ""
        return (
            f"User ({self.language.upper()}): {self.user_text}\n"
            f"Bujji{tool_note}: {self.assistant_text}"
        )


# ── SessionMemory ───────────────────────────────────────────────────────────

class SessionMemory:
    """
    In-RAM sliding-window conversation history for a single voice session.

    The window keeps the last `max_exchanges` turns as full message history.
    Turns that slide out of the window accumulate in `_overflow_turns` and
    are available as a summarised string via get_overflow_summary().

    Thread safety
    -------------
    All public methods acquire `_lock` before reading/writing `_turns` or
    `_overflow_turns`. Safe for Phase 5 async (asyncio runs in one thread,
    but FastAPI may dispatch from a thread pool).

    Parameters
    ----------
    max_exchanges:
        Maximum number of full user+assistant pairs kept in live history.
        Default 5 → ~5 × 300 tokens = 1500 tokens of history, leaving
        headroom in a 2048-token context window.
    session_id:
        Optional identifier. Auto-generated if not provided.
    """

    def __init__(
        self,
        max_exchanges: int = 5,
        session_id:    Optional[str] = None,
    ):
        self._max = max_exchanges
        self.session_id = session_id or str(uuid.uuid4())[:8]
        self._turns:          List[ConversationTurn] = []   # live window
        self._overflow_turns: List[ConversationTurn] = []   # older, to be summarised
        self._overflow_summary: Optional[str]        = None  # lazily updated
        self._lock = threading.Lock()

        logger.info(
            "SessionMemory created: id=%s max_exchanges=%d",
            self.session_id, self._max,
        )

    # ── Write ────────────────────────────────────────────────────────────────

    def add_turn(
        self,
        user_text:      str,
        assistant_text: str,
        language:       str = "en",
        tool_name:      Optional[str] = None,
    ) -> None:
        """
        Record one completed exchange.

        If the window is full, the oldest turn slides into _overflow_turns
        and the overflow summary is marked dirty (needs regeneration).
        """
        turn = ConversationTurn(
            user_text=user_text,
            assistant_text=assistant_text,
            language=language,
            tool_name=tool_name,
        )
        with self._lock:
            self._turns.append(turn)
            if len(self._turns) > self._max:
                evicted = self._turns.pop(0)
                self._overflow_turns.append(evicted)
                self._overflow_summary = None   # mark dirty — regenerate when needed
                logger.debug(
                    "SessionMemory[%s]: evicted oldest turn to overflow "
                    "(live=%d overflow=%d)",
                    self.session_id, len(self._turns), len(self._overflow_turns),
                )

        logger.debug(
            "SessionMemory[%s]: added turn %d | lang=%s | tool=%s | "
            "user='%s...' | reply='%s...'",
            self.session_id,
            self.turn_count,
            language,
            tool_name or "none",
            user_text[:40],
            assistant_text[:40],
        )

    def set_overflow_summary(self, summary: str) -> None:
        """
        Store the pre-computed overflow summary (produced by ContextSummariser).
        Call this after summarisation completes so get_overflow_summary()
        returns it without triggering another summarisation.
        """
        with self._lock:
            self._overflow_summary = summary.strip()
        logger.debug(
            "SessionMemory[%s]: overflow summary updated (%d chars).",
            self.session_id, len(summary),
        )

    def clear(self) -> None:
        """Reset the session (e.g. user says 'forget what I said')."""
        with self._lock:
            self._turns.clear()
            self._overflow_turns.clear()
            self._overflow_summary = None
        logger.info("SessionMemory[%s]: cleared.", self.session_id)

    # ── Read ─────────────────────────────────────────────────────────────────

    def get_history(self) -> List[dict]:
        """
        Return the live window as a flat list of OpenAI-style role/content dicts.

        This is what gets passed to OllamaLLM.generate(history=...).
        Each ConversationTurn expands to two dicts: {role:user} + {role:assistant}.
        """
        with self._lock:
            messages = []
            for turn in self._turns:
                messages.extend(turn.to_messages())
            return messages

    def get_overflow_summary(self) -> Optional[str]:
        """
        Return the summarised text of turns that have slid out of the window.

        Returns None if:
          - No overflow has occurred yet.
          - A summary exists and is up to date.
          - Overflow exists but summary hasn't been generated yet
            (caller should trigger ContextSummariser.summarise() then call
            set_overflow_summary() before the next LLM call).

        Returns the existing summary if up to date (not dirty).
        """
        with self._lock:
            if not self._overflow_turns:
                return None
            if self._overflow_summary is not None:
                return self._overflow_summary
            # Summary is dirty — return None; caller must regenerate.
            return None

    def needs_summarisation(self) -> bool:
        """True if overflow turns exist but summary is dirty (needs regeneration)."""
        with self._lock:
            return bool(self._overflow_turns) and self._overflow_summary is None

    def get_overflow_turns_text(self) -> str:
        """
        Return all overflow turns as plain text (for the summariser to process).
        """
        with self._lock:
            return "\n\n".join(t.to_text() for t in self._overflow_turns)

    @property
    def turn_count(self) -> int:
        """Total turns added (live + overflow)."""
        with self._lock:
            return len(self._turns) + len(self._overflow_turns)

    @property
    def live_count(self) -> int:
        """Turns currently in the live history window."""
        with self._lock:
            return len(self._turns)

    @property
    def overflow_count(self) -> int:
        """Turns that have been evicted from the live window."""
        with self._lock:
            return len(self._overflow_turns)

    def last_turn(self) -> Optional[ConversationTurn]:
        """The most recent exchange, or None if the session is empty."""
        with self._lock:
            return self._turns[-1] if self._turns else None

    # ── Persistence stubs (Phase 6) ──────────────────────────────────────────

    def to_dict(self) -> dict:
        """Serialise to a JSON-safe dict (for Phase 6 SQLite persistence)."""
        with self._lock:
            return {
                "session_id":       self.session_id,
                "max_exchanges":    self._max,
                "turns":            [asdict(t) for t in self._turns],
                "overflow_turns":   [asdict(t) for t in self._overflow_turns],
                "overflow_summary": self._overflow_summary,
            }

    def save_to_disk(self, path: Path) -> None:
        """Write session to a JSON file (Phase 6 hook)."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
                        encoding="utf-8")
        logger.debug("SessionMemory[%s]: saved to %s", self.session_id, path)

    @classmethod
    def load_from_disk(cls, path: Path) -> "SessionMemory":
        """Restore session from a JSON file (Phase 6 hook)."""
        data = json.loads(path.read_text(encoding="utf-8"))
        session = cls(max_exchanges=data["max_exchanges"],
                      session_id=data["session_id"])
        with session._lock:
            session._turns = [
                ConversationTurn(**t) for t in data.get("turns", [])
            ]
            session._overflow_turns = [
                ConversationTurn(**t) for t in data.get("overflow_turns", [])
            ]
            session._overflow_summary = data.get("overflow_summary")
        logger.info(
            "SessionMemory[%s]: loaded from %s (live=%d overflow=%d)",
            session.session_id, path, session.live_count, session.overflow_count,
        )
        return session

    def __repr__(self) -> str:
        return (
            f"SessionMemory(id={self.session_id!r}, "
            f"live={self.live_count}/{self._max}, "
            f"overflow={self.overflow_count}, "
            f"summarised={self._overflow_summary is not None})"
        )
