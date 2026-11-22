"""
database/__init__.py — Compatibility shim.

The project previously planned a PostgreSQL asyncpg setup under this package.
That was never built and is replaced by SQLite in memory/long_term.py.

This package now only exports AsyncSessionLocal as a no-op context manager
so any `from database.session import AsyncSessionLocal` import in legacy code
does not crash at startup.
"""
from database.session import AsyncSessionLocal

__all__ = ["AsyncSessionLocal"]
