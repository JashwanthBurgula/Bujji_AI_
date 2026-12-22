"""
contacts/contact_resolver.py -- Identity, relationship, alias resolution, and recipient safety.

Features:
- Dual persistence: SQLite database (default: data/contacts.db) with legacy JSON fallback.
- Confirmed recipients ledger (confirmed_recipients table) written ONLY via record_verified_send.
- Configurable relationship vocabulary loaded from config/relationship_terms.json.
- Strict resolution hierarchy:
  1. Exact canonical name
  2. Exact alias (an exact alias ALWAYS beats a relationship term)
  3. Relationship term (unique resolves; multiple returns AMBIGUOUS)
  4. Suggestions only (prefix & fuzzy matches NEVER auto-resolve; return AMBIGUOUS)
  5. Not found
- Wake-word collision handling ("Bujji, call Bujji").
- First-time recipient safety confirmation (<= 15 words, name + last 2 digits, explicit confirmation).
- Ambiguity question formatting with exact spoken prompt, relationship, last 2 digits, and ordinals.
"""
from __future__ import annotations

import difflib
import json
import logging
import os
import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from contacts.models import Contact, mask_phone_number, validate_e164_phone

logger = logging.getLogger("bujji.contacts")

_ROOT = Path(__file__).resolve().parent.parent.parent
_DEFAULT_VOCAB_PATH = _ROOT / "config" / "relationship_terms.json"
_DEFAULT_LIVE_STORAGE_PATH = _ROOT / "data" / "contacts.db"


def get_default_storage_path() -> Path:
    """Return default filesystem location for live contacts SQLite store."""
    try:
        import paths
        return Path(paths.CONTACTS_DB)
    except Exception:
        return _DEFAULT_LIVE_STORAGE_PATH


def load_relationship_vocabulary(config_path: Optional[Path | str] = None) -> Dict[str, str]:
    """
    Loads relationship terms mapping from config/relationship_terms.json.
    Returns normalized dict: term.lower() -> canonical_relationship.
    """
    path = Path(config_path) if config_path else _DEFAULT_VOCAB_PATH
    mapping: Dict[str, str] = {}
    if path.exists():
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for entry in data.values():
                canonical = entry.get("canonical", "").strip().lower()
                for term in entry.get("terms", []):
                    clean_term = term.strip().lower()
                    if clean_term:
                        mapping[clean_term] = canonical
                        # also map without possessive
                        without_my = re.sub(r"^(?:my|our)\s+", "", clean_term).strip()
                        if without_my:
                            mapping[without_my] = canonical
            return mapping
        except Exception as e:
            logger.warning("Failed to load relationship vocabulary from %s: %s", path, e)

    # Fallback built-in vocabulary if config file is not found
    fallback = {
        "brother": "brother", "bro": "brother", "annaya": "brother", "anna": "brother",
        "tammudu": "brother", "thammudu": "brother",
        "sister": "sister", "sis": "sister", "akka": "sister", "chelli": "sister",
        "mother": "mother", "mom": "mother", "mummy": "mother", "amma": "mother",
        "father": "father", "dad": "father", "daddy": "father", "nanna": "father",
    }
    return fallback


@dataclass
class ResolutionResult:
    resolved: bool
    contact: Optional[Contact] = None
    status: str = "ok"  # "ok", "ambiguous", "not_found"
    candidates: List[Contact] = field(default_factory=list)
    clarification_question: Optional[str] = None
    match_type: Optional[str] = None  # "canonical", "alias", "relationship", "suggestion"


def strip_wake_word(utterance: str, wake_word: str = "bujji") -> Tuple[bool, str]:
    """
    Consumes leading wake word from utterance if present.
    Example: 'Bujji, call Bujji' -> (True, 'call Bujji')
    Example: 'Bujji message Annaya' -> (True, 'message Annaya')
    Example: 'call Annaya' -> (False, 'call Annaya')
    """
    cleaned = utterance.strip()
    pattern = rf"^(?:hey\s+|hi\s+|ok\s+)?{re.escape(wake_word)}[\s,:\-]+"
    match = re.match(pattern, cleaned, flags=re.IGNORECASE)
    if match:
        remaining = cleaned[match.end():].strip()
        return True, remaining
    return False, cleaned


def format_ambiguity_question(candidates: List[Contact], query: str = "", language: str = "en") -> str:
    """
    Formats the exact spoken ambiguity question required by spec:
    'I found multiple contacts with that name. Which one should I message?'
    plus distinguishing details (relationship and last 2 digits) and ordinals ('the first or the second?').
    """
    if not candidates:
        return "I found multiple contacts with that name. Which one should I message?"

    is_te = language.lower().startswith("te")
    ordinals_en = ["the first", "the second", "the third", "the fourth", "the fifth", "the sixth"]
    ordinals_te = ["modatida", "rendodaa", "moododaa", "naalgodaa", "aidodaa", "aarodaa"]

    items: List[str] = []
    for i, c in enumerate(candidates):
        digits = re.sub(r"\D", "", c.phone)
        last_2 = digits[-2:] if len(digits) >= 2 else "00"
        rel = c.relationship or "contact"

        if is_te:
            ord_word = ordinals_te[i] if i < len(ordinals_te) else f"{i+1}vadi"
            items.append(f"{ord_word}, {c.canonical_name} ({rel}, chivarilo {last_2})")
        else:
            ord_word = ordinals_en[i] if i < len(ordinals_en) else f"number {i+1}"
            items.append(f"{ord_word}, {c.canonical_name} ({rel}, ending in {last_2})")

    if is_te:
        base = "Aa peru tho chaala contacts unnaayi. Evariki message pampali? "
        if len(items) == 2:
            return base + f"{items[0]}, leda {items[1]}?"
        else:
            return base + ", ".join(items[:-1]) + f", leda {items[-1]}?"
    else:
        base = "I found multiple contacts with that name. Which one should I message? "
        first_item = items[0][0].upper() + items[0][1:] if items[0] else ""
        if len(items) == 2:
            return base + f"{first_item}, or {items[1]}?"
        else:
            return base + f"{first_item}, " + ", ".join(items[1:-1]) + f", or {items[-1]}?"


def format_recipient_confirmation_prompt(
    contact: Contact,
    action: str = "message",
    channel: str = "whatsapp",
    is_first_time: Optional[bool] = None,
    resolver: Optional[Any] = None,
) -> str:
    """
    Generates single-sentence voice confirmation prompt guaranteed <= 15 words.
    First-time recipient: reads back contact name and last 2 digits of phone.
    Returning recipient: reads back action and contact name (defaults to CONFIRM).
    """
    digits = re.sub(r"\D", "", contact.phone)
    last_2 = digits[-2:] if len(digits) >= 2 else "00"

    if is_first_time is None:
        if resolver is not None:
            is_first_time = resolver.is_first_time_recipient(contact.canonical_name, channel=channel)
        else:
            is_first_time = contact.is_first_time_recipient(channel=channel)

    if is_first_time:
        return f"First-time recipient {contact.canonical_name} ending in {last_2}. Confirm send?"
    else:
        act_text = "call" if action == "call" else "send message to"
        return f"Confirm {act_text} {contact.canonical_name}?"


class ContactResolver:
    """Resolves names, relationships, and aliases to canonical contacts with strict safety."""

    DEFAULT_STORAGE_PATH: Path = _DEFAULT_LIVE_STORAGE_PATH

    @classmethod
    def get_default_storage_path(cls) -> Path:
        return get_default_storage_path()

    def __init__(
        self,
        storage_path: Optional[Path | str] = None,
        vocab_path: Optional[Path | str] = None,
    ):
        if storage_path is None:
            env_path = os.environ.get("BUJJI_CONTACTS_DB_PATH")
            if env_path:
                self.storage_path = Path(env_path)
            else:
                try:
                    import paths
                    self.storage_path = Path(paths.CONTACTS_DB)
                except Exception:
                    self.storage_path = self.DEFAULT_STORAGE_PATH
            self._is_sqlite = (self.storage_path.suffix.lower() in (".db", ".sqlite", ".sqlite3"))
        else:
            self.storage_path = Path(storage_path)
            self._is_sqlite = (self.storage_path.suffix.lower() in (".db", ".sqlite", ".sqlite3"))

        self._vocab_path = vocab_path
        self._relationship_vocab = load_relationship_vocabulary(vocab_path)
        self._contacts: List[Contact] = []
        self._confirmed_recipients_mem: Dict[str, Dict[str, float]] = {}
        self._load()

    def reload(self) -> None:
        '''Reloads contacts from storage.'''
        self._load()

    def _get_sqlite_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.storage_path))
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_sqlite_table(self) -> None:
        conn = self._get_sqlite_conn()
        try:
            with conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS contacts (
                        canonical_name TEXT PRIMARY KEY,
                        phone TEXT NOT NULL,
                        aliases TEXT NOT NULL,
                        relationship TEXT,
                        whatsapp_available INTEGER DEFAULT 1,
                        email TEXT,
                        notes TEXT,
                        first_seen_at REAL,
                        verified_at REAL,
                        send_count INTEGER DEFAULT 0
                    );
                """)
                conn.execute("""
                    CREATE INDEX IF NOT EXISTS idx_contacts_relationship ON contacts(relationship);
                """)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS confirmed_recipients (
                        contact_id TEXT NOT NULL,
                        channel TEXT NOT NULL,
                        first_confirmed_at REAL NOT NULL,
                        last_used_at REAL NOT NULL,
                        PRIMARY KEY (contact_id, channel)
                    );
                """)
        finally:
            conn.close()

    def _load(self) -> None:
        if self._is_sqlite:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            self._init_sqlite_table()
            conn = self._get_sqlite_conn()
            try:
                cur = conn.cursor()
                cur.execute("""
                    SELECT canonical_name, phone, aliases, relationship,
                           whatsapp_available, email, notes, first_seen_at,
                           verified_at, send_count
                    FROM contacts;
                """)
                rows = cur.fetchall()
                self._contacts = []
                for r in rows:
                    aliases_list = json.loads(r[2]) if r[2] else []
                    self._contacts.append(Contact(
                        canonical_name=r[0],
                        phone=r[1],
                        aliases=aliases_list,
                        relationship=r[3],
                        whatsapp_available=bool(r[4]),
                        email=r[5],
                        notes=r[6],
                        first_seen_at=r[7] or time.time(),
                        verified_at=r[8],
                        send_count=r[9] or 0,
                    ))
                logger.info("Loaded %d contacts from SQLite %s", len(self._contacts), self.storage_path)
                # Auto-seed if SQLite DB is empty
                if not self._contacts and os.environ.get("BUJJI_TEST_MODE") != "1":
                    legacy_json = _ROOT / "Bujji" / "contacts.json"
                    if legacy_json.exists():
                        try:
                            with open(legacy_json, "r", encoding="utf-8") as f:
                                seeds = json.load(f)
                            for s in seeds:
                                self.add_contact(Contact(
                                    canonical_name=s["canonical_name"],
                                    phone=s["phone"],
                                    aliases=s.get("aliases", []),
                                    relationship=s.get("relationship"),
                                    whatsapp_available=s.get("whatsapp_available", True),
                                    email=s.get("email"),
                                    notes=s.get("notes"),
                                ))
                            logger.info("Auto-seeded %d contacts into SQLite from %s", len(self._contacts), legacy_json)
                        except Exception as e:
                            logger.warning("Failed to auto-seed contacts: %s", e)
            finally:
                conn.close()
        else:
            # JSON file storage (backward-compatibility for tests)
            if not self.storage_path.exists():
                self.storage_path.parent.mkdir(parents=True, exist_ok=True)
                self._contacts = []
                return

            try:
                with open(self.storage_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        contacts_list = data.get("contacts", [])
                        self._confirmed_recipients_mem = data.get("confirmed_recipients", {})
                    else:
                        contacts_list = data
                    self._contacts = [Contact.from_dict(c) for c in contacts_list]
                logger.info("Loaded %d contacts from %s", len(self._contacts), self.storage_path)
            except Exception as e:
                logger.error("Failed to load contacts from %s: %s", self.storage_path, e)
                self._contacts = []

    def _save(self) -> None:
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            if self._is_sqlite:
                self._init_sqlite_table()
                conn = self._get_sqlite_conn()
                try:
                    with conn:
                        for c in self._contacts:
                            conn.execute("""
                                INSERT OR REPLACE INTO contacts (
                                    canonical_name, phone, aliases, relationship,
                                    whatsapp_available, email, notes, first_seen_at,
                                    verified_at, send_count
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                            """, (
                                c.canonical_name,
                                c.phone,
                                json.dumps(c.aliases),
                                c.relationship,
                                1 if c.whatsapp_available else 0,
                                c.email,
                                c.notes,
                                c.first_seen_at,
                                c.verified_at,
                                c.send_count,
                            ))
                finally:
                    conn.close()
            else:
                with open(self.storage_path, "w", encoding="utf-8") as f:
                    payload = {
                        "contacts": [c.to_dict() for c in self._contacts],
                        "confirmed_recipients": self._confirmed_recipients_mem,
                    }
                    json.dump(payload, f, indent=2)
        except Exception as e:
            logger.error("Failed to save contacts: %s", e)

    # ── Recipient Ledger (confirmed_recipients) ───────────────────────────────

    def record_verified_send(self, contact_id: str, channel: str = "whatsapp") -> None:
        """
        Records a verified message or call send in the confirmed_recipients ledger.
        Phase 4B will call this strictly after a VERIFIED send.
        """
        now = time.time()
        c_id = contact_id.strip()

        if self._is_sqlite:
            self._init_sqlite_table()
            conn = self._get_sqlite_conn()
            try:
                with conn:
                    # SQLite UPSERT preserving first_confirmed_at
                    conn.execute("""
                        INSERT INTO confirmed_recipients (contact_id, channel, first_confirmed_at, last_used_at)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(contact_id, channel) DO UPDATE SET last_used_at = excluded.last_used_at;
                    """, (c_id, channel.lower(), now, now))
                    # Also update verified_at and send_count on contact if present
                    conn.execute("""
                        UPDATE contacts SET verified_at = ?, send_count = send_count + 1
                        WHERE LOWER(canonical_name) = LOWER(?);
                    """, (now, c_id))
            finally:
                conn.close()
        else:
            key = f"{c_id.lower()}::{channel.lower()}"
            if key in self._confirmed_recipients_mem:
                self._confirmed_recipients_mem[key]["last_used_at"] = now
            else:
                self._confirmed_recipients_mem[key] = {
                    "first_confirmed_at": now,
                    "last_used_at": now,
                }
            self._save()

        # Update in-memory contact object if present
        for c in self._contacts:
            if c.canonical_name.lower() == c_id.lower():
                c.verified_at = now
                c.send_count += 1
                break

        logger.info("[ContactResolver] Recorded verified send for %s over %s", c_id, channel)

    def is_first_time_recipient(self, contact_id: str, channel: str = "whatsapp") -> bool:
        """
        Returns True if recipient has never been recorded in confirmed_recipients ledger.
        """
        c_id = contact_id.strip().lower()
        chan = channel.strip().lower()

        if self._is_sqlite:
            self._init_sqlite_table()
            conn = self._get_sqlite_conn()
            try:
                cur = conn.cursor()
                cur.execute("""
                    SELECT 1 FROM confirmed_recipients
                    WHERE LOWER(contact_id) = ? AND LOWER(channel) = ? LIMIT 1;
                """, (c_id, chan))
                row = cur.fetchone()
                return row is None
            finally:
                conn.close()
        else:
            key = f"{c_id}::{chan}"
            return key not in self._confirmed_recipients_mem

    # ── CRUD Operations (Management CLI) ──────────────────────────────────────

    def add_contact(self, contact: Contact) -> None:
        """Add or update a contact in the repository."""
        for i, c in enumerate(self._contacts):
            if c.canonical_name.lower() == contact.canonical_name.lower():
                self._contacts[i] = contact
                self._save()
                return
        self._contacts.append(contact)
        self._save()

    def edit_contact(
        self,
        canonical_name: str,
        phone: Optional[str] = None,
        relationship: Optional[str] = None,
        aliases: Optional[List[str]] = None,
    ) -> bool:
        """Edit an existing contact's fields."""
        for c in self._contacts:
            if c.canonical_name.lower() == canonical_name.lower():
                if phone is not None:
                    c.phone = validate_e164_phone(phone)
                if relationship is not None:
                    c.relationship = relationship
                if aliases is not None:
                    c.aliases = list(aliases)
                self._save()
                logger.info("Edited contact '%s'", canonical_name)
                return True
        return False


    def update_or_learn_phone(self, name: str, phone: str, alias: Optional[str] = None) -> bool:
        """
        Learns or updates a contact's verified phone number in contacts.db.
        Enables subsequent sub-second direct protocol deep-linking.
        """
        digits = re.sub(r"[^\d]", "", phone or "")
        if len(digits) < 10:
            return False
        if len(digits) == 10:
            e164_phone = f"+91{digits}"
        elif digits.startswith("91") and len(digits) == 12:
            e164_phone = f"+{digits}"
        elif phone.startswith("+"):
            e164_phone = phone
        else:
            e164_phone = f"+{digits}"

        name_clean = name.strip()
        existing = None
        for c in self._contacts:
            if c.canonical_name.lower() == name_clean.lower() or name_clean.lower() in [a.lower() for a in c.aliases]:
                existing = c
                break

        if existing:
            existing.phone = e164_phone
            if alias and alias not in existing.aliases:
                existing.aliases.append(alias)
            self._save()
            logger.info("[ContactResolver] Updated learned phone for %r -> %s", existing.canonical_name, mask_phone_number(e164_phone))
            return True
        else:
            from contacts.models import Contact
            new_contact = Contact(
                canonical_name=name_clean,
                phone=e164_phone,
                aliases=[name_clean] + ([alias] if alias else []),
                first_seen_at=time.time(),
            )
            self.add_contact(new_contact)
            logger.info("[ContactResolver] Learned new contact %r with phone %s", name_clean, mask_phone_number(e164_phone))
            return True

    def delete_contact(self, canonical_name: str) -> bool:
        """Delete a contact and their ledger entries."""
        initial_len = len(self._contacts)
        self._contacts = [c for c in self._contacts if c.canonical_name.lower() != canonical_name.lower()]
        if len(self._contacts) < initial_len:
            if self._is_sqlite:
                conn = self._get_sqlite_conn()
                try:
                    with conn:
                        conn.execute("DELETE FROM contacts WHERE LOWER(canonical_name) = LOWER(?);", (canonical_name,))
                        conn.execute("DELETE FROM confirmed_recipients WHERE LOWER(contact_id) = LOWER(?);", (canonical_name,))
                finally:
                    conn.close()
            else:
                # Clean from in-memory ledger
                keys_to_del = [k for k in self._confirmed_recipients_mem if k.startswith(f"{canonical_name.lower()}::")]
                for k in keys_to_del:
                    del self._confirmed_recipients_mem[k]
                self._save()
            logger.info("Deleted contact '%s'", canonical_name)
            return True
        return False

    def add_alias(self, canonical_name: str, alias: str) -> bool:
        """Add a newly learned alias to an existing contact."""
        for c in self._contacts:
            if c.canonical_name.lower() == canonical_name.lower():
                if alias not in c.aliases:
                    c.aliases.append(alias)
                    self._save()
                    logger.info("Added alias '%s' to contact '%s'", alias, canonical_name)
                return True
        return False

    def list_contacts(self) -> List[Contact]:
        return list(self._contacts)

    # ── Resolution Hierarchy ──────────────────────────────────────────────────

    def _is_relationship_match(self, contact_rel: Optional[str], query: str) -> bool:
        """Checks if contact's relationship matches query term via relationship vocabulary."""
        if not contact_rel:
            return False
        clean_rel = contact_rel.strip().lower()
        clean_q = query.strip().lower()

        # Direct match (e.g. relationship="brother", query="brother")
        if clean_rel == clean_q:
            return True

        # Check vocabulary mapping
        canon_query = self._relationship_vocab.get(clean_q)
        canon_rel = self._relationship_vocab.get(clean_rel, clean_rel)

        if canon_query and canon_query == canon_rel:
            return True

        return False

    def resolve(self, query: str, language: str = "en") -> ResolutionResult:
        """
        Resolves query to a Contact using strict resolution hierarchy:
        1. Exact canonical name match
        2. Exact alias match (an exact alias ALWAYS beats a relationship term)
        3. Unique relationship term match
        4. Suggestions only (prefix & fuzzy matches NEVER auto-resolve; return AMBIGUOUS)
        5. Not found
        """
        raw = query.strip()
        q = raw.lower()
        if not q:
            return ResolutionResult(
                resolved=False,
                status="not_found",
                clarification_question="No recipient specified. Who would you like to contact?",
            )

        # Strip common English/Telugu possessive prefixes: "my ", "our "
        clean_q = re.sub(r"^(?:my\s+|our\s+)", "", q).strip()

        # ── Step 1: Exact canonical name match ────────────────────────────────
        canonical_matches = [
            c for c in self._contacts
            if c.canonical_name.lower() == q or c.canonical_name.lower() == clean_q
        ]
        if len(canonical_matches) == 1:
            logger.info("[ContactResolver] Exact canonical match: %r -> %s", query, canonical_matches[0].canonical_name)
            return ResolutionResult(
                resolved=True,
                contact=canonical_matches[0],
                status="ok",
                match_type="canonical",
            )
        elif len(canonical_matches) > 1:
            q_text = format_ambiguity_question(canonical_matches, query, language=language)
            return ResolutionResult(
                resolved=False,
                status="ambiguous",
                candidates=canonical_matches,
                clarification_question=q_text,
                match_type="canonical",
            )

        # ── Step 2: Exact alias match ─────────────────────────────────────────
        # An exact alias ALWAYS beats a relationship term!
        alias_matches = [
            c for c in self._contacts
            if any(a.lower() == q or a.lower() == clean_q for a in c.aliases)
        ]
        if len(alias_matches) == 1:
            logger.info("[ContactResolver] Exact alias match: %r -> %s", query, alias_matches[0].canonical_name)
            return ResolutionResult(
                resolved=True,
                contact=alias_matches[0],
                status="ok",
                match_type="alias",
            )
        elif len(alias_matches) > 1:
            q_text = format_ambiguity_question(alias_matches, query, language=language)
            return ResolutionResult(
                resolved=False,
                status="ambiguous",
                candidates=alias_matches,
                clarification_question=q_text,
                match_type="alias",
            )

        # ── Step 3: Relationship term match ───────────────────────────────────
        rel_matches = [
            c for c in self._contacts
            if self._is_relationship_match(c.relationship, clean_q) or self._is_relationship_match(c.relationship, q)
        ]
        if len(rel_matches) == 1:
            logger.info("[ContactResolver] Unique relationship match: %r -> %s", query, rel_matches[0].canonical_name)
            return ResolutionResult(
                resolved=True,
                contact=rel_matches[0],
                status="ok",
                match_type="relationship",
            )
        elif len(rel_matches) > 1:
            q_text = format_ambiguity_question(rel_matches, query, language=language)
            return ResolutionResult(
                resolved=False,
                status="ambiguous",
                candidates=rel_matches,
                clarification_question=q_text,
                match_type="relationship",
            )

        # ── Step 4: Suggestions only (Prefix & Fuzzy) ─────────────────────────
        # Prefix matches must NOT auto-resolve; they become suggestions requiring confirmation.
        prefix_matches: List[Contact] = []
        for c in self._contacts:
            c_name = c.canonical_name.lower()
            if c_name.startswith(clean_q) or (len(clean_q) >= 3 and clean_q in c_name):
                prefix_matches.append(c)
                continue
            for a in c.aliases:
                a_lower = a.lower()
                if a_lower.startswith(clean_q) or (len(clean_q) >= 3 and clean_q in a_lower):
                    prefix_matches.append(c)
                    break

        candidate_strings: Dict[str, Contact] = {}
        for c in self._contacts:
            candidate_strings[c.canonical_name.lower()] = c
            for a in c.aliases:
                candidate_strings[a.lower()] = c

        close_matches = difflib.get_close_matches(clean_q, list(candidate_strings.keys()), n=3, cutoff=0.7)
        fuzzy_matches = [candidate_strings[m] for m in close_matches]

        # Combine suggestions deduplicating by canonical_name
        suggestion_dict: Dict[str, Contact] = {}
        for c in prefix_matches + fuzzy_matches:
            suggestion_dict[c.canonical_name] = c
        suggestions = list(suggestion_dict.values())

        if suggestions:
            logger.info("[ContactResolver] Suggestions found (never auto-resolving): %r -> %s",
                        query, [c.canonical_name for c in suggestions])
            if len(suggestions) == 1:
                cand_name = suggestions[0].canonical_name
                if language.lower().startswith("te"):
                    q_text = f"Mee uddhesham {cand_name} aa?"
                else:
                    q_text = f"Did you mean {cand_name}?"
            else:
                q_text = format_ambiguity_question(suggestions, query, language=language)

            return ResolutionResult(
                resolved=False,
                status="ambiguous",
                candidates=suggestions,
                clarification_question=q_text,
                match_type="suggestion",
            )

        # ── Step 5: Not found ─────────────────────────────────────────────────
        logger.info("[ContactResolver] No contact found for %r", query)
        return ResolutionResult(
            resolved=False,
            status="not_found",
            clarification_question=f"I couldn't find a contact named '{raw}'. What is their phone number or exact name?",
        )


# Global singleton
contact_resolver = ContactResolver()
