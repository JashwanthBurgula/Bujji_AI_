"""
memory/conversation_manager.py

ConversationManager orchestrates sessions and SessionMemory in RAM while
delegating persistence to LongTermMemory (SQLite).

Design changes vs. previous version
-------------------------------------
- Removed PostgreSQL / SQLAlchemy / AsyncSessionLocal dependency.
  Architecture is SQLite-only (stdlib sqlite3 via LongTermMemory).
- Removed loguru dependency. Uses stdlib logging like the rest of backend.
- Fixed import paths: 'core.identity' not 'backend.core.identity', etc.
- resume_last_session() is now synchronous and uses LTM.get_recent_turns().
- add_turn() is now synchronous; persistence is done via LTM.save_turn().
"""
from __future__ import annotations

import logging
from typing import Optional, List, Dict

from core.identity import get_identity_manager
from memory.session import SessionMemory
from memory.long_term import LongTermMemory

logger = logging.getLogger("bujji.conversation_manager")


class ConversationManager:
    """
    Orchestrates a single user's conversation session.

    Responsibilities
    ----------------
    - Maintains a SessionMemory (in-RAM sliding window).
    - Delegates persistence (conversation turns + long-term memory) to LTM.
    - Binds sessions to the stable UUID from IdentityManager.

    Usage (voice_loop / API)
    -------------------------
        mgr = ConversationManager(ltm=ltm_instance)
        session = mgr.get_session_memory()
        mgr.add_turn(user_text="...", assistant_text="...")
    """

    def __init__(
        self,
        ltm: Optional[LongTermMemory] = None,
        max_exchanges: int = 5,
    ):
        self._identity = get_identity_manager()
        self._max_exchanges = max_exchanges

        # If an external LTM is provided, share it (avoids opening a second DB connection).
        # Otherwise, create our own.
        if ltm is not None:
            self._ltm = ltm
            self._owns_ltm = False
        else:
            self._ltm = LongTermMemory(user_id=self.user_id, llm=None)
            self._owns_ltm = True

        self._session_memory: Optional[SessionMemory] = None

    # ── Properties ────────────────────────────────────────────────────────────

    @property
    def user_id(self) -> str:
        return self._identity.current_user()

    @property
    def session_id(self) -> Optional[str]:
        return self._session_memory.session_id if self._session_memory else None

    @property
    def turn_count(self) -> int:
        return self._session_memory.turn_count if self._session_memory else 0

    # ── Session management ────────────────────────────────────────────────────

    def get_session_memory(self) -> SessionMemory:
        """Return the current SessionMemory, creating one if needed."""
        if self._session_memory is None:
            self._session_memory = SessionMemory(max_exchanges=self._max_exchanges)
            logger.info(
                "ConversationManager: new session %s for user %s",
                self._session_memory.session_id, self.user_id,
            )
        return self._session_memory

    def resume_last_session(self) -> SessionMemory:
        """
        Restore the most recent turns from the SQLite DB into a fresh
        SessionMemory so Bujji has some conversational context after restart.

        Returns the SessionMemory (populated if turns exist, empty otherwise).
        This method is fully synchronous — no asyncio.run() required.
        """
        session = SessionMemory(max_exchanges=self._max_exchanges)
        self._session_memory = session

        try:
            turns = self._ltm.get_recent_turns(limit=self._max_exchanges * 2)
            if not turns:
                logger.info(
                    "ConversationManager: no prior turns found for user %s — fresh session.",
                    self.user_id,
                )
                return session

            # Pair individual rows (role='user' + role='assistant') back into
            # complete ConversationTurn entries.
            pending_user: Optional[str] = None
            pending_lang: str = "en"
            for t in turns:
                if t["role"] == "user":
                    if pending_user is not None:
                        # Unpaired user message — flush as empty-reply turn
                        session.add_turn(
                            user_text=pending_user,
                            assistant_text="",
                            language=pending_lang,
                        )
                    pending_user = t["content"]
                    pending_lang = t.get("language", "en")
                else:  # assistant row
                    if pending_user is not None:
                        session.add_turn(
                            user_text=pending_user,
                            assistant_text=t["content"],
                            language=t.get("language", pending_lang),
                        )
                        pending_user = None
                    else:
                        # Orphaned assistant row — best effort
                        session.add_turn(
                            user_text="",
                            assistant_text=t["content"],
                            language=t.get("language", "en"),
                        )

            if pending_user is not None:
                session.add_turn(
                    user_text=pending_user, assistant_text="", language=pending_lang
                )

            logger.info(
                "ConversationManager: resumed session %s (%d turns) for user %s",
                session.session_id, session.turn_count, self.user_id,
            )
        except Exception as e:
            logger.error(
                "ConversationManager: resume_last_session failed (%s) — starting fresh.", e
            )

        return session

    # ── Turn management ───────────────────────────────────────────────────────

    def add_turn(
        self,
        user_text: str,
        assistant_text: str,
        language: str = "en",
        tool_name: Optional[str] = None,
    ) -> None:
        """
        Add a turn to SessionMemory and persist it via LTM.

        This is synchronous. FastAPI routes that call this should use
        starlette.concurrency.run_in_threadpool() if calling from async context.
        """
        session = self.get_session_memory()
        session.add_turn(
            user_text=user_text,
            assistant_text=assistant_text,
            language=language,
            tool_name=tool_name,
        )
        # LTM.save_turn() persists conversation rows AND extracts memories.
        try:
            self._ltm.save_turn(
                user_text=user_text,
                assistant_text=assistant_text,
                language=language,
                tool_name=tool_name,
            )
        except Exception as e:
            logger.error("ConversationManager: save_turn failed: %s", e)

    # ── Query helpers ─────────────────────────────────────────────────────────

    def get_recent_history(self) -> List[Dict]:
        """Return the current in-RAM session history as role/content dicts."""
        return self.get_session_memory().get_history()

    def search_memories(self, query: str, limit: int = 8) -> List[Dict]:
        """Delegate to LTM semantic/keyword search."""
        return self._ltm.search_memories(query, limit=limit)

    def load_context(self, user_text: str) -> str:
        """Delegate to LTM context loader (injects relevant memories for LLM)."""
        return self._ltm.load_context(user_text)

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def close(self) -> None:
        """Close the LTM connection if we own it."""
        if self._owns_ltm:
            try:
                self._ltm.close()
            except Exception:
                pass
