"""
memory/long_term.py -- Phase 4: Intelligent long-term memory for Bujji.

Architecture
------------
Storage  : SQLite (stdlib, zero-install, single-file under the active project data/)
Vectors  : ChromaDB (optional, graceful fallback to keyword search)
Extract  : LLM-powered MemoryExtractor (Phase 4) with regex fallback
API      : 100% synchronous, thread-safe (threading.Lock per instance)
Users    : fully isolated per user_id (multi-user ready)

Schema (Phase 4)
----------------
  conversations(id, user_id, session_id, role, content, language, tool_name, created_at)
  memories(id, user_id, category, key_text, value_text, importance, source,
           created_at, updated_at)

Migration system
----------------
  Every startup runs _migrate(conn) which:
    1. Inspects existing tables via PRAGMA table_info.
    2. Adds any missing columns with ALTER TABLE (non-destructive).
    3. Creates any missing indexes (CREATE INDEX IF NOT EXISTS is idempotent).
    4. Backlills default values for newly-added columns in existing rows.
    5. Logs every change so the user can see what was upgraded.

  Adding a new column for a future phase only requires adding it to
  _MIGRATIONS['memories'] or _MIGRATIONS['conversations'] -- no other
  code change is needed.
"""
from __future__ import annotations

import os
import re
import sqlite3
import threading
import logging
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Dict, Tuple

logger = logging.getLogger("bujji.ltm")

# ── Configurable paths ────────────────────────────────────────────────────────
try:
    from paths import MEMORY_DB as _DEFAULT_DB, CHROMA_DIR as _DEFAULT_CHROMA
except Exception:
    _here = Path(__file__).resolve().parent.parent
    _DEFAULT_DB = _here.parent / "data" / "bujji_memory.db"
    _DEFAULT_CHROMA = _here.parent / "data" / "chroma"

# ── Base schema: CREATE TABLE IF NOT EXISTS (always safe to run) ──────────────
# NOTE: The memories table here does NOT include the UNIQUE constraint because
# it is used as a safe minimum-schema bootstrap. The migration engine adds the
# constraint by rebuilding the table when it detects it is missing.
_BASE_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT    NOT NULL,
    session_id  TEXT    NOT NULL,
    role        TEXT    NOT NULL,
    content     TEXT    NOT NULL,
    language    TEXT    DEFAULT 'en',
    tool_name   TEXT,
    created_at  TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS memories (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT    NOT NULL,
    key_text    TEXT    NOT NULL,
    value_text  TEXT    NOT NULL,
    created_at  TEXT    NOT NULL
);

-- Phase 6B: Proactive reminders (scheduled speech triggers)
CREATE TABLE IF NOT EXISTS reminders (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT    NOT NULL,
    message     TEXT    NOT NULL,      -- what Bujji will say when triggered
    remind_at   TEXT    NOT NULL,      -- ISO-8601 UTC datetime or HH:MM for daily
    language    TEXT    DEFAULT 'en',  -- language for TTS ('en' or 'te')
    repeat      TEXT    DEFAULT NULL,  -- NULL | 'daily' | 'weekly' | 'hourly'
    created_at  TEXT    NOT NULL,
    fired_at    TEXT    DEFAULT NULL,  -- NULL until first trigger
    active      INTEGER DEFAULT 1      -- 0 = dismissed / deleted
);

CREATE TABLE IF NOT EXISTS _schema_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    applied_at  TEXT    NOT NULL,
    description TEXT    NOT NULL
);
"""

# Full target schema for the memories table (used when rebuilding to add UNIQUE).
# This is what memories looks like after ALL migrations have been applied.
_MEMORIES_TARGET_SCHEMA = """
CREATE TABLE memories (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT    NOT NULL,
    category    TEXT    DEFAULT 'facts',
    key_text    TEXT    NOT NULL,
    value_text  TEXT    NOT NULL,
    importance  INTEGER DEFAULT 5,
    source      TEXT    DEFAULT 'user',
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL,
    UNIQUE (user_id, key_text)
)
"""

# ── Migration manifest ────────────────────────────────────────────────────────
# Each entry describes a column or index that MUST exist for the current phase.
# To add a future column: append one entry here. Nothing else changes.
#
# Format for columns:
#   {
#     "type":    "column",
#     "table":   "<table name>",
#     "column":  "<column name>",
#     "ddl":     "<ALTER TABLE ... ADD COLUMN ... >",
#     "backfill": "<UPDATE ... SET column=... WHERE column IS NULL>",  # optional
#     "description": "<human-readable label>",
#   }
#
# Format for indexes:
#   {
#     "type":       "index",
#     "name":       "<index name>",
#     "ddl":        "<CREATE INDEX IF NOT EXISTS ...>",
#     "description": "<human-readable label>",
#   }
#
# Format for table rebuild (adds UNIQUE constraint by recreating the table):
#   {
#     "type":         "rebuild_unique",
#     "table":        "<table name>",
#     "target_schema": "<CREATE TABLE ... with UNIQUE>",
#     "columns":      [list of columns to copy in SELECT],
#     "description":  "<human-readable label>",
#   }

_MIGRATIONS: List[Dict] = [

    # ── Phase 4 columns on `memories` ────────────────────────────────────────

    {
        "type":    "column",
        "table":   "memories",
        "column":  "category",
        "ddl":     "ALTER TABLE memories ADD COLUMN category TEXT DEFAULT 'facts'",
        "backfill":"UPDATE memories SET category='facts' WHERE category IS NULL",
        "description": "memories.category (memory type classification)",
    },
    {
        "type":    "column",
        "table":   "memories",
        "column":  "importance",
        "ddl":     "ALTER TABLE memories ADD COLUMN importance INTEGER DEFAULT 5",
        "backfill":"UPDATE memories SET importance=5 WHERE importance IS NULL",
        "description": "memories.importance (relevance weight 1-10)",
    },
    {
        "type":    "column",
        "table":   "memories",
        "column":  "source",
        "ddl":     "ALTER TABLE memories ADD COLUMN source TEXT DEFAULT 'user'",
        "backfill":"UPDATE memories SET source='user' WHERE source IS NULL",
        "description": "memories.source (extraction origin)",
    },
    {
        "type":    "column",
        "table":   "memories",
        "column":  "updated_at",
        "ddl":     "ALTER TABLE memories ADD COLUMN updated_at TEXT",
        # Back-fill: copy created_at so ORDER BY updated_at works on old rows
        "backfill":"UPDATE memories SET updated_at=created_at WHERE updated_at IS NULL",
        "description": "memories.updated_at (last modification timestamp)",
    },

    # ── Phase 4 UNIQUE constraint on memories (user_id, key_text) ─────────────
    # SQLite cannot add UNIQUE via ALTER TABLE.
    # We rebuild the table using the standard rename-copy-drop pattern.
    # This step runs AFTER all column additions so the rebuilt table includes
    # every column. It is safe to run multiple times (idempotent check first).
    {
        "type":          "rebuild_unique",
        "table":         "memories",
        "target_schema": _MEMORIES_TARGET_SCHEMA,
        "columns": [
            "user_id", "category", "key_text", "value_text",
            "importance", "source", "created_at", "updated_at",
        ],
        "description": "memories UNIQUE(user_id, key_text) constraint",
    },

    # ── Phase 4 columns on `conversations` ───────────────────────────────────

    {
        "type":    "column",
        "table":   "conversations",
        "column":  "language",
        "ddl":     "ALTER TABLE conversations ADD COLUMN language TEXT DEFAULT 'en'",
        "backfill":"UPDATE conversations SET language='en' WHERE language IS NULL",
        "description": "conversations.language (detected language code)",
    },
    {
        "type":    "column",
        "table":   "conversations",
        "column":  "tool_name",
        "ddl":     "ALTER TABLE conversations ADD COLUMN tool_name TEXT",
        "description": "conversations.tool_name (tool used in this turn)",
    },

    # ── Phase 4 indexes ───────────────────────────────────────────────────────

    {
        "type":        "index",
        "name":        "idx_conv_user_session",
        "ddl":         "CREATE INDEX IF NOT EXISTS idx_conv_user_session "
                       "ON conversations (user_id, session_id, created_at)",
        "description": "index: conversations(user_id, session_id, created_at)",
    },
    {
        "type":        "index",
        "name":        "idx_mem_user_importance",
        "ddl":         "CREATE INDEX IF NOT EXISTS idx_mem_user_importance "
                       "ON memories (user_id, importance DESC, updated_at DESC)",
        "description": "index: memories(user_id, importance DESC, updated_at DESC)",
    },
    {
        "type":        "index",
        "name":        "idx_mem_category",
        "ddl":         "CREATE INDEX IF NOT EXISTS idx_mem_category "
                       "ON memories (user_id, category)",
        "description": "index: memories(user_id, category)",
    },

    # ── Phase 5 placeholders (uncomment when needed) ──────────────────────────
    # {
    #     "type":    "column",
    #     "table":   "memories",
    #     "column":  "confidence",
    #     "ddl":     "ALTER TABLE memories ADD COLUMN confidence REAL DEFAULT 1.0",
    #     "backfill":"UPDATE memories SET confidence=1.0 WHERE confidence IS NULL",
    #     "description": "memories.confidence (extraction confidence 0.0-1.0)",
    # },

    # ── Phase 6B: Reminder indexes ────────────────────────────────────────────
    {
        "type":        "index",
        "name":        "idx_reminders_user_active",
        "ddl":         "CREATE INDEX IF NOT EXISTS idx_reminders_user_active "
                       "ON reminders (user_id, active, remind_at)",
        "description": "index: reminders(user_id, active, remind_at) for scheduler polling",
    },

    # ── Phase 6B.1: event_type column on reminders ────────────────────────────
    {
        "type":        "column",
        "table":       "reminders",
        "column":      "event_type",
        "ddl":         "ALTER TABLE reminders ADD COLUMN event_type TEXT DEFAULT 'reminder'",
        "backfill":    "UPDATE reminders SET event_type='reminder' WHERE event_type IS NULL",
        "description": "reminders.event_type (reminder | alarm | timer) — Phase 6B.1",
    },
]


# ── Schema migration engine ───────────────────────────────────────────────────

def _get_table_columns(conn: sqlite3.Connection, table: str) -> set:
    """Return the set of column names currently in `table`."""
    try:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        return {row[1] for row in rows}  # row[1] = column name
    except Exception:
        return set()


def _get_index_names(conn: sqlite3.Connection) -> set:
    """Return the set of index names currently in the database."""
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'"
        ).fetchall()
        return {row[0] for row in rows}
    except Exception:
        return set()


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def _has_unique_constraint(conn: sqlite3.Connection, table: str, columns: Tuple[str, ...]) -> bool:
    """
    Return True if `table` already has a UNIQUE constraint covering exactly
    the given columns (in any order).

    Strategy: inspect sqlite_master for the table's CREATE TABLE SQL and
    look for a UNIQUE clause containing those column names.  This is
    reliable even when SQLite has rewritten the schema internally.
    """
    try:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
            (table,)
        ).fetchone()
        if row is None:
            return False
        sql = row[0].lower()
        # Check that UNIQUE appears and all target columns appear after it
        if "unique" not in sql:
            return False
        # Verify all columns appear in the CREATE TABLE body
        return all(col.lower() in sql for col in columns)
    except Exception:
        return False


def _rebuild_table_with_unique(
    conn:          sqlite3.Connection,
    table:         str,
    target_schema: str,
    columns:       List[str],
    description:   str,
) -> bool:
    """
    Rebuild `table` with a new schema (which may include UNIQUE constraints)
    by using the standard SQLite rename-copy-drop approach:

      1. Rename current table  →  <table>_old_migration
      2. CREATE new table with target schema
      3. INSERT INTO new table SELECT columns FROM old table
      4. DROP old table
      5. COMMIT

    All existing data is preserved.  Returns True if the rebuild was
    performed, False if it was skipped (e.g. table did not exist).
    All steps run inside a single transaction so a crash leaves the
    database in the original state.
    """
    if not _table_exists(conn, table):
        logger.warning("LTM migration rebuild: table '%s' not found, skipping.", table)
        return False

    tmp = f"{table}_old_migration"
    col_list = ", ".join(columns)
    logger.info("LTM migration: rebuilding '%s' to add UNIQUE constraint ...", table)
    try:
        # Disable auto-commit; we want an explicit transaction.
        conn.execute("BEGIN")
        conn.execute(f"ALTER TABLE {table} RENAME TO {tmp}")
        conn.execute(target_schema)
        conn.execute(
            f"INSERT INTO {table} ({col_list}) "
            f"SELECT {col_list} FROM {tmp}"
        )
        conn.execute(f"DROP TABLE {tmp}")
        conn.execute("COMMIT")
        logger.info("LTM migration: rebuild of '%s' completed, %s", table, description)
        return True
    except Exception as e:
        logger.error(
            "LTM migration: rebuild of '%s' failed: %s — rolling back.", table, e
        )
        try:
            conn.execute("ROLLBACK")
            # If the rename succeeded but rest failed, restore original name
            if _table_exists(conn, tmp) and not _table_exists(conn, table):
                conn.execute(f"ALTER TABLE {tmp} RENAME TO {table}")
                conn.commit()
        except Exception:
            pass
        return False


def _migrate(conn: sqlite3.Connection) -> None:
    """
    Run all pending migrations idempotently.

    Safe to call on:
      - A brand-new empty database (fast exit — nothing to migrate).
      - A Phase 3 database (adds columns, rebuilds table for UNIQUE, creates indexes).
      - An already fully-migrated Phase 4+ database (detects nothing to do, fast exit).

    Never drops user data. Never raises an exception that would prevent startup.
    If a step fails it logs a warning and continues — degraded operation is
    always better than a crashed startup.
    """
    any_change = False

    try:
        for spec in _MIGRATIONS:
            kind = spec["type"]
            desc = spec["description"]

            # ── Column addition ───────────────────────────────────────────────
            if kind == "column":
                table  = spec["table"]
                column = spec["column"]
                existing = _get_table_columns(conn, table)
                if column in existing:
                    continue  # already present

                logger.info("LTM migration: adding %s", desc)
                try:
                    conn.execute(spec["ddl"])
                    conn.commit()
                    any_change = True
                except sqlite3.OperationalError as e:
                    if "duplicate column" in str(e).lower():
                        logger.debug("LTM migration: column already exists (race): %s", desc)
                    else:
                        logger.warning("LTM migration: ALTER TABLE failed for %s: %s", desc, e)
                        continue

                backfill_sql = spec.get("backfill")
                if backfill_sql:
                    try:
                        conn.execute(backfill_sql)
                        conn.commit()
                        logger.info("LTM migration: back-filled %s", desc)
                    except Exception as e:
                        logger.warning("LTM migration: back-fill failed for %s: %s", desc, e)

            # ── Table rebuild to add UNIQUE constraint ────────────────────────
            elif kind == "rebuild_unique":
                table   = spec["table"]
                columns = spec["columns"]
                # Check whether the UNIQUE constraint already exists
                if _has_unique_constraint(conn, table, tuple(columns)):
                    logger.debug("LTM migration: UNIQUE already present on '%s', skip.", table)
                    continue
                if not _table_exists(conn, table):
                    logger.debug("LTM migration: table '%s' not found, skip rebuild.", table)
                    continue
                rebuilt = _rebuild_table_with_unique(
                    conn,
                    table=table,
                    target_schema=spec["target_schema"],
                    columns=columns,
                    description=desc,
                )
                if rebuilt:
                    any_change = True

            # ── Index creation ────────────────────────────────────────────────
            elif kind == "index":
                name = spec["name"]
                if name in _get_index_names(conn):
                    continue

                logger.info("LTM migration: creating %s", desc)
                try:
                    conn.execute(spec["ddl"])
                    conn.commit()
                    any_change = True
                except Exception as e:
                    logger.warning("LTM migration: index creation failed for %s: %s", desc, e)

        if any_change:
            now = datetime.utcnow().isoformat()
            try:
                conn.execute(
                    "INSERT INTO _schema_log (applied_at, description) VALUES (?, ?)",
                    (now, f"Migration applied ({len(_MIGRATIONS)} specs checked)"),
                )
                conn.commit()
            except Exception:
                pass  # log table is best-effort
            logger.info("LTM: Database migration completed successfully.")
        else:
            logger.info("LTM: Database already up to date.")

    except Exception as e:
        # Migration must NEVER crash startup.
        logger.error("LTM: Migration encountered an unexpected error: %s", e)
        logger.error("LTM: Startup will continue; some features may degrade.")



# ── Forget / delete command patterns ─────────────────────────────────────────
_FORGET_RE = re.compile(
    r"\b(?:forget|delete|remove|clear|erase|don'?t\s+remember)\b.{0,30}?\b(?P<topic>\w[\w\s]{2,40})",
    re.IGNORECASE,
)

# ── Explicit remember command patterns ───────────────────────────────────────
# Captures: "remember X", "note that X", "keep in mind X", "make a note of X",
#           "save this: X", "don't forget X", "store X"
# Also handles "Bujji, remember X" (name prefix).
#
# Deliberately EXCLUDES questions:
#   "what do you remember..." → the trigger word is preceded by 'you'
#   "do you remember..."      → the trigger word is preceded by 'you'
# We check that the trigger word is NOT preceded by 'you ' (fixed-width lookbehind).
_REMEMBER_RE = re.compile(
    r"(?<!you )"                           # not "do you remember" / "can you remember"
    r"\b(?:remember|note\s+that|keep\s+in\s+mind|make\s+a\s+note\s+(?:of|that)|"
    r"save\s+this[:\s]|don'?t\s+forget|memorize)\b[:\s,]+(?P<fact>[^\?]{5,})",
    re.IGNORECASE,
)


# ── Relevance filter ──────────────────────────────────────────────────────────
_PHONE_LIKE_DIGIT_RE = re.compile(
    r"(?<!\w)"
    r"(?:"
      r"(?:\+\d{1,3}[\s\-]?)?"
      r"(?:\(?\d{2,5}\)?[\s\-]?)?"
      r"\d{3,4}[\s\-]\d{3,4}[\s\-]\d{4}"          # formatted international/local phone (e.g. 555-010-0199)
    r"|"
      r"(?:\+\d{1,3}[\s\-]?)?"
      r"(?:0|\b)[6-9]\d{2}[\s\-]?\d{3}[\s\-]?\d{4}" # 10-digit Indian phone (e.g. +91 987 654 3210)
    r"|"
      r"(?:\+\d{1,3}[\s\-]?)?"
      r"\b[6-9]\d{4}[\s\-]\d{5}\b"                  # 10-digit Indian phone (5-5 split: 98765 43210)
    r"|"
      r"(?:\+\d{1,3}[\s\-]?)?"
      r"\b[6-9]\d{9}\b"                             # 10-digit continuous Indian phone (+919876543210 or 9876543210)
    r"|"
      r"\+\d{1,3}[\s\-]?(?:\(?\d{2,5}\)?[\s\-]?)?\d{3,5}[\s\-]?\d{3,5}" # generic international phone with +
    r")"
    r"(?!\w)"
)


def _mask_phone_digits_in_text(text: str) -> str:
    """
    Masks phone-number-like digit sequences to generic [number] to preserve privacy in LLM context.
    Avoids masking dates (e.g. 20261021, 2026-10-21), order IDs (e.g. ORD-98765), or unrelated integers.
    """
    if not text or not isinstance(text, str):
        return str(text or "")

    return _PHONE_LIKE_DIGIT_RE.sub("[number]", text)


def _is_relevant(memory: Dict, query_words: set) -> bool:
    """Return True if the memory has at least one meaningful word in common with the query."""
    mem_words = set(
        re.findall(r"\b\w{3,}\b",
                   (memory.get("key_text", "") + " " + memory.get("value_text", "")).lower())
    )
    return bool(query_words & mem_words)


# ── Main class ────────────────────────────────────────────────────────────────

class LongTermMemory:
    """
    Phase 4 long-term memory: LLM-extracted, typed, update-aware, SQLite-backed.

    Parameters
    ----------
    user_id:    Stable identifier for the user (from core.identity).
    session_id: Current session label for grouping conversations.
    llm:        OllamaLLM instance for LLM-powered extraction. If None,
                falls back to regex-only extraction.
    """

    def __init__(
        self,
        user_id:    str,
        session_id: Optional[str] = None,
        llm=None,
    ):
        self.user_id    = user_id
        self.session_id = session_id or "default"
        self._lock      = threading.Lock()

        # Lazy-import extractor to avoid circular imports at module load time
        from memory.extractor import MemoryExtractor
        self._extractor = MemoryExtractor(llm=llm)

        # Resolve configurable paths
        db_path     = Path(os.environ.get("BUJJI_DB_PATH",     str(_DEFAULT_DB)))
        chroma_path = Path(os.environ.get("BUJJI_CHROMA_PATH", str(_DEFAULT_CHROMA)))
        db_path.parent.mkdir(parents=True, exist_ok=True)

        # ── SQLite: open connection ───────────────────────────────────────────
        is_new = not db_path.exists()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")

        # ── Step 1: Create base tables if they don't exist ────────────────────
        self._conn.executescript(_BASE_SCHEMA)
        self._conn.commit()

        # ── Step 2: Automatic schema migration ───────────────────────────────
        if is_new:
            logger.info("LTM: New database created at %s (user=%s)", db_path, user_id)
        else:
            logger.info("LTM: Existing database detected at %s (user=%s)", db_path, user_id)

        _migrate(self._conn)

        # ── Step 3: ChromaDB (optional semantic search) ───────────────────────
        self._chroma = None
        try:
            import chromadb
            client = chromadb.PersistentClient(path=str(chroma_path))
            self._chroma = client.get_or_create_collection(
                name="bujji_memories",
                metadata={"hnsw:space": "cosine"},
            )
            logger.info("LTM: ChromaDB ready at %s", chroma_path)
        except Exception as e:
            logger.info("LTM: ChromaDB unavailable (%s) -- keyword search only", e)

    # ── Public API ────────────────────────────────────────────────────────────

    def update_session(self, session_id: str) -> None:
        self.session_id = session_id

    def save_turn(
        self,
        user_text:      str,
        assistant_text: str,
        language:       str = "en",
        tool_name:      Optional[str] = None,
    ) -> None:
        """
        Persist one conversation turn and extract + store memories.
        Also detects 'forget X' commands and deletes matching memories.
        """
        now = datetime.utcnow().isoformat()
        with self._lock:
            try:
                cur = self._conn.cursor()
                cur.execute(
                    "INSERT INTO conversations "
                    "(user_id, session_id, role, content, language, tool_name, created_at) "
                    "VALUES (?, ?, 'user', ?, ?, ?, ?)",
                    (self.user_id, self.session_id, user_text, language, tool_name, now),
                )
                cur.execute(
                    "INSERT INTO conversations "
                    "(user_id, session_id, role, content, language, tool_name, created_at) "
                    "VALUES (?, ?, 'assistant', ?, ?, ?, ?)",
                    (self.user_id, self.session_id, assistant_text, language, tool_name, now),
                )
                self._conn.commit()
            except Exception as e:
                logger.error("LTM: save_turn DB error: %s", e)
                try:
                    self._conn.rollback()
                except Exception:
                    pass

        # Forget-command detection and memory extraction run outside the lock
        self._handle_forget_command(user_text)
        self._handle_remember_command(user_text)  # explicit "remember X" → direct save
        self._extract_and_save(user_text)

    def load_context(
        self,
        user_text: str,
        max_memories: int = 8,
        excluded_categories: Optional[List[str]] = None,
    ) -> str:
        """
        Return relevant long-term memories as a context string for the LLM.
        Applies relevance filtering and excludes privacy-sensitive categories
        (e.g., contacts, relationships) by default per Decision D3 / ADR-008.
        """
        if excluded_categories is None:
            try:
                from config.settings import settings
                excluded_categories = settings.get_effective_gemini_excluded_categories()
            except Exception:
                excluded_categories = ["contacts", "relationships"]

        all_memories = self._retrieve(user_text, limit=max_memories * 2)
        if not all_memories:
            return ""

        # Privacy exclusion: never send contacts or relationships to cloud LLMs
        if excluded_categories:
            excl_set = {c.lower() for c in excluded_categories}
            all_memories = [m for m in all_memories if m.get("category", "").lower() not in excl_set]
            if not all_memories:
                return ""

        query_words = set(re.findall(r"\b\w{3,}\b", user_text.lower()))
        if query_words:
            relevant = [m for m in all_memories if _is_relevant(m, query_words)]
            if not relevant:
                # Filter was too aggressive — fall back to top-N without filter
                relevant = all_memories
        else:
            relevant = all_memories

        relevant = relevant[:max_memories]
        if not relevant:
            return ""

        lines = [
            f"- [{m['category']}] {_mask_phone_digits_in_text(m['key_text'])}: {_mask_phone_digits_in_text(m['value_text'])}"
            for m in relevant
        ]
        return "Things I know about you:\n" + "\n".join(lines)

    def save_memory(
        self,
        key:        str,
        value:      str,
        category:   str = "facts",
        importance: int = 5,
        source:     str = "user",
    ) -> None:
        """Directly upsert a memory entry. Callable from external code."""
        self._upsert_memory(key, value, category, importance, source)

    def forget_topic(self, topic: str) -> int:
        """Delete all memories whose key_text or value_text contains `topic`."""
        topic_lower = topic.lower().strip()
        if not topic_lower:
            return 0
        with self._lock:
            try:
                cur = self._conn.cursor()
                cur.execute(
                    "DELETE FROM memories WHERE user_id=? "
                    "AND (LOWER(key_text) LIKE ? OR LOWER(value_text) LIKE ?)",
                    (self.user_id, f"%{topic_lower}%", f"%{topic_lower}%"),
                )
                deleted = cur.rowcount
                self._conn.commit()
                if deleted:
                    logger.info("LTM: forgot %d memories matching '%s'", deleted, topic)
                return deleted
            except Exception as e:
                logger.error("LTM: forget_topic failed: %s", e)
                return 0

    def search_memories(self, query: str, limit: int = 8) -> List[Dict]:
        """Public memory search (for API / UI / future agents)."""
        return self._retrieve(query, limit=limit)

    def get_all_memories(self, category: Optional[str] = None) -> List[Dict]:
        """Return all memories for this user, optionally filtered by category."""
        with self._lock:
            try:
                cur = self._conn.cursor()
                if category:
                    cur.execute(
                        "SELECT key_text, value_text, category, importance, updated_at "
                        "FROM memories WHERE user_id=? AND category=? "
                        "ORDER BY importance DESC, updated_at DESC",
                        (self.user_id, category),
                    )
                else:
                    cur.execute(
                        "SELECT key_text, value_text, category, importance, updated_at "
                        "FROM memories WHERE user_id=? "
                        "ORDER BY importance DESC, updated_at DESC",
                        (self.user_id,),
                    )
                return [
                    {"key_text": r[0], "value_text": r[1], "category": r[2],
                     "importance": r[3], "updated_at": r[4]}
                    for r in cur.fetchall()
                ]
            except Exception as e:
                logger.error("LTM: get_all_memories failed: %s", e)
                return []

    def get_recent_turns(self, limit: int = 20) -> List[Dict]:
        """Return the most recent conversation turns for this session."""
        with self._lock:
            try:
                cur = self._conn.cursor()
                cur.execute(
                    "SELECT role, content, language, created_at FROM conversations "
                    "WHERE user_id=? AND session_id=? "
                    "ORDER BY created_at DESC LIMIT ?",
                    (self.user_id, self.session_id, limit),
                )
                rows = cur.fetchall()
                return [
                    {"role": r[0], "content": r[1], "language": r[2], "created_at": r[3]}
                    for r in reversed(rows)
                ]
            except Exception as e:
                logger.error("LTM: get_recent_turns failed: %s", e)
                return []

    def close(self) -> None:
        """Close the SQLite connection cleanly."""
        try:
            with self._lock:
                self._conn.close()
        except Exception:
            pass

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _handle_forget_command(self, text: str) -> None:
        """Detect 'forget X' commands in user speech and delete matching memories."""
        m = _FORGET_RE.search(text)
        if not m:
            return
        try:
            topic = m.group("topic")
        except IndexError:
            return
        if topic:
            topic = topic.strip()
            deleted = self.forget_topic(topic)
            if deleted:
                logger.info("LTM: forget command -- removed %d memories for '%s'", deleted, topic)

    def _handle_remember_command(self, text: str) -> None:
        """
        Detect explicit 'remember X' commands and save them directly as facts.

        This handles cases the LLM extractor misses because they are NOT
        personal biographical facts — e.g. arbitrary codes, notes, tasks.

        Examples caught:
          "remember to code 2175B"
          "note that the wifi password is abc123"
          "don't forget I have a meeting at 5pm"
          "keep in mind the server IP is 192.168.1.10"
        """
        m = _REMEMBER_RE.search(text)
        if not m:
            return
        try:
            fact = m.group("fact")
        except IndexError:
            return
        if not fact:
            return
        fact = fact.strip()
        # Use the full phrase as key (truncated) and value
        key   = fact[:80]
        value = fact[:512]
        self._upsert_memory(
            key=key,
            value=value,
            category="facts",
            importance=7,   # higher than generic extracted (5) — user explicitly asked
            source="user",
        )
        logger.info("LTM: explicit remember command saved: %r", key)

    def _extract_and_save(self, user_text: str) -> None:
        """Run MemoryExtractor on user utterance and persist any candidates found."""
        try:
            candidates = self._extractor.extract(user_text)
        except Exception as e:
            logger.error("LTM: extraction error: %s", e)
            return

        for c in candidates:
            self._upsert_memory(
                key=c.get("key", ""),
                value=c.get("value", user_text[:512]),
                category=c.get("category", "facts"),
                importance=c.get("importance", 5),
                source="extracted",
            )

    def _upsert_memory(
        self,
        key:        str,
        value:      str,
        category:   str = "facts",
        importance: int = 5,
        source:     str = "user",
    ) -> None:
        """
        Upsert a memory row.

        If the same (user_id, key_text) already exists:
          - value_text, category, importance, updated_at are refreshed.
          - created_at is preserved (never overwritten).
        This ensures corrections ("my favourite colour is blue" after
        "my favourite colour is black") update rather than duplicate.
        """
        key   = (key   or "").strip()[:128]
        value = (value or "").strip()[:1024]
        if not key or not value:
            return
        now = datetime.utcnow().isoformat()
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO memories "
                    "(user_id, category, key_text, value_text, importance, source, "
                    " created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(user_id, key_text) DO UPDATE SET "
                    "  value_text=excluded.value_text, "
                    "  category=excluded.category, "
                    "  importance=excluded.importance, "
                    "  source=excluded.source, "
                    "  updated_at=excluded.updated_at",
                    (self.user_id, category, key, value, importance, source, now, now),
                )
                self._conn.commit()
                logger.info("LTM: upserted memory [%s] key='%s'", category, key[:60])
            except sqlite3.OperationalError as e:
                # ON CONFLICT ... DO UPDATE requires the UNIQUE constraint.
                # If the constraint is missing (extremely old Phase 2 schema),
                # fall back to a plain INSERT to avoid crashing.
                if "no such column" in str(e) or "syntax error" in str(e):
                    logger.warning("LTM: UPSERT fallback (schema not fully migrated?): %s", e)
                    try:
                        self._conn.execute(
                            "INSERT OR IGNORE INTO memories "
                            "(user_id, category, key_text, value_text, importance, source, "
                            " created_at, updated_at) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (self.user_id, category, key, value, importance, source, now, now),
                        )
                        self._conn.commit()
                    except Exception as e2:
                        logger.error("LTM: fallback INSERT also failed: %s", e2)
                else:
                    logger.error("LTM: upsert failed for key='%s': %s", key[:60], e)
                    try:
                        self._conn.rollback()
                    except Exception:
                        pass
            except Exception as e:
                logger.error("LTM: upsert failed for key='%s': %s", key[:60], e)
                try:
                    self._conn.rollback()
                except Exception:
                    pass

        # Sync to ChromaDB (optional, non-fatal)
        if self._chroma is not None:
            try:
                doc_id = f"{self.user_id}::{key[:100]}"
                self._chroma.upsert(
                    ids=[doc_id],
                    documents=[f"{key}: {value}"],
                    metadatas=[{
                        "user_id":  self.user_id,
                        "key_text": key,
                        "category": category,
                    }],
                )
            except Exception as e:
                logger.debug("LTM: ChromaDB upsert non-fatal: %s", e)

    def _retrieve(self, query: str, limit: int = 8) -> List[Dict]:
        """Retrieve memories: ChromaDB semantic → keyword LIKE → importance top-N."""
        if self._chroma is not None:
            try:
                count = self._chroma.count()
                if count > 0:
                    results = self._chroma.query(
                        query_texts=[query],
                        n_results=min(limit, count),
                        where={"user_id": self.user_id},
                    )
                    ids = results.get("ids", [[]])[0]
                    if ids:
                        keys = [i.split("::", 1)[1] for i in ids if "::" in i]
                        mems = self._fetch_by_keys(keys, limit)
                        if mems:
                            return mems
            except Exception as e:
                logger.debug("LTM: ChromaDB query failed (non-fatal): %s", e)

        return self._keyword_search(query, limit)

    def _keyword_search(self, query: str, limit: int = 8) -> List[Dict]:
        """LIKE-based keyword search across key_text and value_text."""
        words = [w for w in re.findall(r"\b\w{3,}\b", query.lower())]
        if not words:
            return self._top_memories(limit)
        with self._lock:
            try:
                cur = self._conn.cursor()
                clauses = " OR ".join(
                    ["(LOWER(key_text) LIKE ? OR LOWER(value_text) LIKE ?)"] * len(words)
                )
                params: list = []
                for w in words:
                    params.extend([f"%{w}%", f"%{w}%"])
                params.extend([self.user_id, limit])
                cur.execute(
                    f"SELECT key_text, value_text, category, importance FROM memories "
                    f"WHERE ({clauses}) AND user_id=? "
                    f"ORDER BY importance DESC, updated_at DESC LIMIT ?",
                    params,
                )
                rows = cur.fetchall()
                return self._rows_to_dicts(rows) if rows else self._top_memories(limit)
            except Exception as e:
                logger.error("LTM: keyword search failed: %s", e)
                return []

    def _fetch_by_keys(self, keys: List[str], limit: int) -> List[Dict]:
        """Fetch specific memories by their key_text values (used after ChromaDB lookup)."""
        if not keys:
            return []
        with self._lock:
            try:
                ph = ",".join("?" * len(keys))
                cur = self._conn.cursor()
                cur.execute(
                    f"SELECT key_text, value_text, category, importance FROM memories "
                    f"WHERE user_id=? AND key_text IN ({ph}) "
                    f"ORDER BY importance DESC LIMIT ?",
                    [self.user_id, *keys, limit],
                )
                return self._rows_to_dicts(cur.fetchall())
            except Exception as e:
                logger.error("LTM: fetch_by_keys failed: %s", e)
                return []

    def _top_memories(self, limit: int) -> List[Dict]:
        """Return highest-importance memories when no keyword match is found."""
        with self._lock:
            try:
                cur = self._conn.cursor()
                cur.execute(
                    "SELECT key_text, value_text, category, importance FROM memories "
                    "WHERE user_id=? ORDER BY importance DESC, updated_at DESC LIMIT ?",
                    (self.user_id, limit),
                )
                return self._rows_to_dicts(cur.fetchall())
            except Exception as e:
                logger.error("LTM: top_memories failed: %s", e)
                return []

    @staticmethod
    def _rows_to_dicts(rows) -> List[Dict]:
        return [
            {"key_text": r[0], "value_text": r[1], "category": r[2], "importance": r[3]}
            for r in rows
        ]
