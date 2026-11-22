"""
memory/conversation_service.py

Thin compatibility shim.

Previous version used SQLAlchemy + asyncpg (PostgreSQL). Architecture was
simplified to SQLite + stdlib sqlite3. All real work is now done by
LongTermMemory. This file keeps the same class name so any external import
continues to resolve, but delegates to LTM via ConversationManager.

If you are adding new features, work in long_term.py or conversation_manager.py
directly. This module exists only to avoid broken-import errors.
"""
from __future__ import annotations

import logging
from typing import Optional, List, Dict, Any
from uuid import uuid4

logger = logging.getLogger("bujji.conversation_service")


class ConversationService:
    """
    Legacy compatibility wrapper around LongTermMemory.

    The old implementation used SQLAlchemy AsyncSession. That layer has been
    removed. This class is a thin no-op shim. ConversationManager now handles
    persistence directly via LongTermMemory.
    """

    def __init__(self, db=None):
        # db was an AsyncSession; no longer used
        if db is not None:
            logger.debug("ConversationService: db argument ignored (SQLite mode).")

    async def create_session(self, user_id: str) -> str:
        """Return a new session_id (UUID-based, 8 chars)."""
        session_id = str(uuid4())[:8]
        logger.info("ConversationService: created session %s for user %s", session_id, user_id)
        return session_id

    async def resume_last_session(self, user_id: str) -> Optional[str]:
        """
        Previously returned the most recent PostgreSQL session_id.
        Now always returns None — session restoration is handled by
        ConversationManager.resume_last_session() via LTM.get_recent_turns().
        """
        return None

    async def add_turn(
        self,
        user_id: str,
        session_id: str,
        speaker: str,
        message: str,
        language: Optional[str] = None,
        tool_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Stub: persistence is done by LTM.save_turn(). This is a no-op.
        Returns a minimal dict for API compatibility.
        """
        return {
            "user_id": user_id,
            "session_id": session_id,
            "role": speaker,
            "content": message,
            "language": language,
        }

    async def get_recent_turns(
        self,
        user_id: str,
        session_id: str,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        """
        Previously queried PostgreSQL. Now a no-op stub.
        Use LongTermMemory.get_recent_turns() instead.
        """
        return []

    async def get_session_history(
        self,
        user_id: str,
        session_id: str,
    ) -> List[Dict[str, Any]]:
        return []

    async def list_sessions(self, user_id: str) -> List[str]:
        return []

    async def close_session(self, user_id: str, session_id: str) -> bool:
        return True

    async def delete_session(self, user_id: str, session_id: str) -> int:
        return 0
