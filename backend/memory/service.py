"""
memory/service.py -- MemoryService: unified facade over LongTermMemory.

This module satisfies legacy imports (from memory.service import MemoryService)
while delegating all actual work to the synchronous SQLite LongTermMemory.

No PostgreSQL, no asyncio, no external dependencies beyond LongTermMemory.
"""
from __future__ import annotations
import logging
import os
from typing import Any, Dict, List, Optional
from memory.long_term import LongTermMemory

logger = logging.getLogger("bujji.memory.service")


def _resolve_user_id() -> str:
    """Return the stable user_id from IdentityManager, with env-var fallback."""
    try:
        from core.identity import get_identity_manager
        return get_identity_manager().current_user()
    except Exception:
        # Fallback: honour BUJJI_USER_ID env var if IdentityManager is unavailable
        return os.environ.get("BUJJI_USER_ID", "default")


class MemoryService:
    """
    Unified memory facade.

    user_id defaults to the IdentityManager's current user so callers
    that do not pass an explicit user_id always get the correct identity.
    The llm parameter enables LLM-powered extraction (Phase 4).
    """

    def __init__(self, user_id: Optional[str] = None, llm: Any = None, **kwargs: Any) -> None:
        self.user_id = user_id or _resolve_user_id()
        self._ltm = LongTermMemory(user_id=self.user_id, llm=llm)

    # ── Core API (mirrors LongTermMemory) ─────────────────────────────────

    def save_turn(
        self,
        user_text:      str,
        assistant_text: str,
        language:       str = "en",
        tool_name:      Optional[str] = None,
    ) -> None:
        self._ltm.save_turn(user_text, assistant_text, language, tool_name)

    def load_context(self, user_text: str, max_memories: int = 8) -> str:
        return self._ltm.load_context(user_text, max_memories)

    def search_memories(self, query: str, limit: int = 8) -> List[Dict[str, Any]]:
        return self._ltm.search_memories(query, limit)

    def save_memory(
        self,
        key: str,
        value: str,
        category: str = "facts",
        importance: int = 5,
    ) -> None:
        self._ltm.save_memory(key, value, category, importance)

    def forget_topic(self, topic: str) -> int:
        return self._ltm.forget_topic(topic)

    def get_all_memories(self, category: Optional[str] = None) -> List[Dict[str, Any]]:
        return self._ltm.get_all_memories(category)

    def get_recent_turns(self, limit: int = 20) -> List[Dict[str, Any]]:
        return self._ltm.get_recent_turns(limit)

    def update_session(self, session_id: str) -> None:
        self._ltm.update_session(session_id)

    def close(self) -> None:
        self._ltm.close()

    # ── Async shim (for legacy context.py / ContextBuilder) ───────────────

    async def hybrid_retrieve(self, query: Optional[str] = None, limit: int = 10, **kwargs: Any) -> List[Dict[str, Any]]:
        """Async-compatible wrapper (runs synchronous SQLite search)."""
        return self._ltm.search_memories(query or "", limit=limit)

    # ── Delegation helpers ────────────────────────────────────────────────

    def __repr__(self) -> str:
        return f"MemoryService(user_id={self.user_id!r})"
