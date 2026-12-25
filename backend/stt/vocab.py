"""
stt/vocab.py -- Editable personal vocabulary biasing for faster-whisper.

Loads project terms, apps, and Telugu command lexicon from config/stt_vocab.json
(overrideable via BUJJI_STT_VOCAB_PATH). Optionally enriches hotwords at runtime
with local contact first names from data/contacts.db — never logs or commits them.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger("bujji.stt.vocab")

_DEFAULT_VOCAB_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "stt_vocab.json"
_MAX_PROMPT_CHARS = 400
_MAX_HOTWORDS_CHARS = 350


class STTVocabFile(BaseModel):
    """Schema for the user-editable config/stt_vocab.json file."""

    model_config = ConfigDict(extra="ignore")

    projects: List[str] = Field(default_factory=list)
    places: List[str] = Field(default_factory=list)
    apps: List[str] = Field(default_factory=list)
    telugu_commands: List[str] = Field(default_factory=list)
    telugu_script: List[str] = Field(default_factory=list)
    custom_terms: List[str] = Field(default_factory=list)


class VocabPrompts(BaseModel):
    """Ready-to-use Whisper initial_prompt and hotwords strings."""

    model_config = ConfigDict(frozen=True)

    english_prompt: str
    bilingual_prompt: str
    hotwords: str
    term_count: int = Field(ge=0)


def _dedupe_keep_order(items: List[str]) -> List[str]:
    seen: set[str] = set()
    out: List[str] = []
    for raw in items:
        term = (raw or "").strip()
        if not term:
            continue
        key = term.lower()
        if key not in seen:
            seen.add(key)
            out.append(term)
    return out


def _truncate_join(items: List[str], sep: str, max_chars: int) -> str:
    acc: List[str] = []
    length = 0
    for term in items:
        extra = len(term) + (len(sep) if acc else 0)
        if length + extra > max_chars:
            break
        acc.append(term)
        length += extra
    return sep.join(acc)


def _load_local_contact_names(contacts_db: Optional[Path] = None) -> List[str]:
    """Read display names & aliases only (never phone numbers or log output) from local SQLite contacts DB."""
    if os.environ.get("BUJJI_LOCAL_CONTACT_BIAS", "true").strip().lower() not in {"1", "true", "yes", "on"}:
        return []
    try:
        if contacts_db is None:
            env_db = os.environ.get("BUJJI_CONTACTS_DB_PATH", "").strip()
            if env_db:
                contacts_db = Path(env_db).expanduser()
            else:
                from paths import CONTACTS_DB

                contacts_db = Path(CONTACTS_DB)
        if not contacts_db.exists():
            return []
        names: List[str] = []
        with closing(sqlite3.connect(str(contacts_db), timeout=1.0)) as conn:
            cols = {
                str(r[1]).lower()
                for r in conn.execute("PRAGMA table_info(contacts)").fetchall()
            }
            if "canonical_name" not in cols:
                return []
            if "aliases" in cols:
                rows = conn.execute(
                    "SELECT canonical_name, aliases FROM contacts LIMIT 50"
                ).fetchall()
                for r in rows:
                    if r and r[0]:
                        names.append(str(r[0]).strip())
                    if r and len(r) > 1 and r[1]:
                        raw_a = str(r[1]).strip()
                        try:
                            parsed = json.loads(raw_a)
                            if isinstance(parsed, list):
                                names.extend(str(a).strip() for a in parsed if a)
                        except Exception:
                            names.extend(p.strip() for p in raw_a.split(",") if p.strip())
            else:
                rows = conn.execute(
                    "SELECT canonical_name FROM contacts LIMIT 50"
                ).fetchall()
                names.extend(str(r[0]).strip() for r in rows if r and r[0])
        return _dedupe_keep_order(names)[:50]
    except Exception:
        # Missing/migrating local DB must never block STT startup
        return []


def load_vocab_file(vocab_path: Optional[Path | str] = None) -> STTVocabFile:
    """Load the editable STT vocabulary JSON file; return safe defaults if absent."""
    env_override = os.environ.get("BUJJI_STT_VOCAB_PATH", "").strip()
    path = Path(vocab_path) if vocab_path else (Path(env_override) if env_override else _DEFAULT_VOCAB_PATH)
    if not path.exists():
        logger.warning("STT vocab file not found at %s; using built-in defaults.", path)
        return STTVocabFile(
            projects=["Bujji", "ByteSentinel", "AiVideozz"],
            places=["Hyderabad"],
            apps=["YouTube", "Chrome", "WhatsApp", "Spotify", "VS Code", "Notepad"],
            telugu_commands=["ippudu", "entha", "cheyyi", "aapu", "cheppu", "mariyu", "kani"],
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return STTVocabFile.model_validate(data)
    except Exception as exc:
        logger.warning("Failed to parse STT vocab file %s (%s); using built-in defaults.", path, exc)
        return STTVocabFile(
            projects=["Bujji", "ByteSentinel", "AiVideozz"],
            places=["Hyderabad"],
            apps=["YouTube", "Chrome", "WhatsApp", "Spotify", "VS Code", "Notepad"],
            telugu_commands=["ippudu", "entha", "cheyyi", "aapu", "cheppu", "mariyu", "kani"],
        )


def build_vocab_prompts(
    vocab_path: Optional[Path | str] = None,
    *,
    include_local_contacts: bool = True,
    extra_terms: Optional[List[str]] = None,
) -> VocabPrompts:
    """Build bounded initial_prompt and hotwords strings for faster-whisper."""
    vocab = load_vocab_file(vocab_path)
    contact_names = _load_local_contact_names() if include_local_contacts else []

    en_terms = _dedupe_keep_order(
        vocab.projects + vocab.places + vocab.apps + vocab.custom_terms + (extra_terms or []) + contact_names
    )
    te_terms = _dedupe_keep_order(vocab.telugu_commands + vocab.telugu_script)
    all_hotwords = _dedupe_keep_order(
        vocab.projects + vocab.places + vocab.apps + vocab.telugu_commands + vocab.custom_terms + (extra_terms or []) + contact_names
    )

    en_list = _truncate_join(en_terms, ", ", _MAX_PROMPT_CHARS - 60)
    english_prompt = f"Bujji commands: {en_list}."
    te_list = _truncate_join(te_terms, ", ", 160)
    bilingual_prompt = f"Bujji commands: {en_list}. Telugu: {te_list}."[:_MAX_PROMPT_CHARS]
    hotwords = _truncate_join(all_hotwords, " ", _MAX_HOTWORDS_CHARS)

    return VocabPrompts(
        english_prompt=english_prompt,
        bilingual_prompt=bilingual_prompt,
        hotwords=hotwords,
        term_count=len(all_hotwords),
    )
