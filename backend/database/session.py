"""
database/session.py — AsyncSessionLocal compatibility shim.

The old plan used SQLAlchemy asyncpg sessions connected to PostgreSQL.
That has been replaced by synchronous SQLite in memory/long_term.py.

AsyncSessionLocal is kept as an async context manager that produces a
null-object (NullSession) so any remaining `async with AsyncSessionLocal() as db:`
blocks in legacy code do not crash. All DB operations on NullSession are
no-ops and log a DEBUG warning.

Real persistence goes through memory.long_term.LongTermMemory directly.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator

logger = logging.getLogger("bujji.database")


class _NullSession:
    """
    Placeholder async session object.

    Any code that still tries to do `await self.db.execute(...)` will get
    a no-op result rather than crashing.  A DEBUG log is emitted so it is
    visible that legacy code paths are still being called.
    """

    async def execute(self, *args, **kwargs):
        logger.debug(
            "NullSession.execute() called — no PostgreSQL is configured. "
            "Persistence goes through LongTermMemory (SQLite)."
        )
        return _NullResult()

    async def commit(self):
        pass

    async def rollback(self):
        pass

    async def refresh(self, *args, **kwargs):
        pass

    def add(self, *args, **kwargs):
        pass

    async def close(self):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


class _NullResult:
    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def scalars(self):
        return self

    def all(self):
        return []

    def scalar_one_or_none(self):
        return None


@asynccontextmanager
async def AsyncSessionLocal() -> AsyncGenerator[_NullSession, None]:
    """
    Drop-in replacement for the old SQLAlchemy async_sessionmaker.

    Usage (unchanged from old code):
        async with AsyncSessionLocal() as db:
            svc = ConversationService(db)
            ...

    The session produced is a NullSession — safe to use but all SQL is silently
    ignored. Real persistence uses LongTermMemory (SQLite) directly.
    """
    logger.debug(
        "AsyncSessionLocal(): returning NullSession — "
        "PostgreSQL is not configured. Use LongTermMemory for persistence."
    )
    yield _NullSession()
