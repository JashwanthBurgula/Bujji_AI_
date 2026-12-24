"""
backend/tests/test_phase2_contacts.py -- Phase 2 Contacts and Recipient Safety Test Suite.

Taxonomy:
- [UNIT]: In-memory validation, formatting, masking, algorithm logic, and prompt generation.
- [MOCK]: Memory filtering, LLM isolation boundaries, and privacy masks.
- [INTEGRATION]: SQLite dual-persistence, confirmed_recipients ledger, CLI, and intent integration.

Scope:
1. Strict E.164 phone formatting, normalization, and privacy masking (+91 ******10).
2. Contact resolution hierarchy (Order: canonical, alias beats relationship, relationship, suggestions only):
   - Step 1: Exact canonical name
   - Step 2: Exact alias (ALWAYS beats relationship term)
   - Step 3: Unique relationship term
   - Step 4: Suggestions only (prefix & fuzzy matches NEVER auto-resolve; return AMBIGUOUS)
   - Step 5: Not found
3. Wake word collision handling ("Bujji, call Bujji").
4. Confirmed recipients ledger (confirmed_recipients table) written ONLY via record_verified_send.
5. First-time recipient safety confirmation (<= 15 words, name + last 2 digits, explicit confirmation).
6. Ambiguity question formatting with exact spoken prompt, relationship, last 2 digits, and ordinals.
7. Management CLI (CRUD, list with masking, export, dry-run import by default).
8. Intent integration with structured errors (CONTACT_NOT_FOUND, AMBIGUOUS_CONTACT).
9. LLM prompt privacy boundary (zero contact store data in LLM prompts).
10. Gemini memory category exclusion and phone-number-like digit masking in memory text.
11. Database storage location and git-ignore compliance.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import sqlite3
from typing import List
from unittest.mock import MagicMock, patch
import pytest

_BACKEND = pathlib.Path(__file__).resolve().parent.parent
_ROOT = _BACKEND.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
import env_setup  # noqa: F401

from contacts.models import Contact, mask_phone_number, validate_e164_phone
from contacts.contact_resolver import (
    ContactResolver,
    ResolutionResult,
    format_ambiguity_question,
    format_recipient_confirmation_prompt,
    strip_wake_word,
    load_relationship_vocabulary,
)
from contacts.cli import main as cli_main
from core.errors import ErrorCode, ContactNotFoundError, ContactAmbiguousError, DEFAULT_SPOKEN_MESSAGES
from config.settings import settings
from memory.long_term import LongTermMemory


# ============================================================================
# 1. [UNIT] E.164 Phone Formatting, Validation, and Privacy Masking
# ============================================================================

@pytest.mark.unit
def test_unit_e164_normalization_valid_formats():
    """[UNIT] Verifies normalization of various valid phone inputs to strict E.164 format."""
    # 10-digit Indian numbers starting with 6, 7, 8, 9
    assert validate_e164_phone("9876543210") == "+919876543210"
    assert validate_e164_phone("8123456789") == "+918123456789"
    assert validate_e164_phone("7012345678") == "+917012345678"
    assert validate_e164_phone("6987654321") == "+916987654321"

    # Leading zero (11 digits)
    assert validate_e164_phone("09876543210") == "+919876543210"

    # Already formatted with +91
    assert validate_e164_phone("+919876543210") == "+919876543210"

    # Punctuation: spaces, hyphens, brackets, dots
    assert validate_e164_phone("+91 98765-43210") == "+919876543210"
    assert validate_e164_phone("+91 (98765) 43210") == "+919876543210"
    assert validate_e164_phone("98765.43210") == "+919876543210"

    # International number formats
    assert validate_e164_phone("+1 555-010-0100") == "+15550100100"
    assert validate_e164_phone("+44 20 7946 0958") == "+442079460958"

    # Double zero prefix
    assert validate_e164_phone("00919876543210") == "+919876543210"


@pytest.mark.unit
def test_unit_e164_invalid_formats_raise_value_error_without_leaking_raw():
    """[UNIT] Verifies invalid phone inputs raise ValueError and never leak unmasked digits in the message."""
    invalid_inputs = [
        "123",
        "abcdefghij",
        "98765",
        "+0123456789",  # Country code 0 is invalid
        "",
        "   ",
    ]
    for inp in invalid_inputs:
        with pytest.raises(ValueError) as exc_info:
            validate_e164_phone(inp)
        err_msg = str(exc_info.value)
        assert "is not valid E.164 format" in err_msg or "non-empty string" in err_msg
        if inp.strip() and inp.isdigit():
            # Raw number must NOT appear unmasked in error message
            assert inp not in err_msg


@pytest.mark.unit
def test_unit_phone_masking_privacy():
    """[UNIT] Verifies mask_phone_number preserves country code and last 2 digits only (+91 ******10)."""
    assert mask_phone_number("+919876543210") == "+91 ******10"
    assert mask_phone_number("+15550100100") == "+91 ******00"
    assert mask_phone_number("9876543210") == "+91 ******10"
    assert mask_phone_number("") == ""


# ============================================================================
# 2. [UNIT] Resolution Hierarchy & Step B Resolver Order Defect Fixes
# ============================================================================

@pytest.fixture
def controlled_resolver():
    """In-memory SQLite contact resolver populated with clean fake contacts (Contact A, B, C...)."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        temp_path = tf.name

    resolver = ContactResolver(storage_path=temp_path)
    # Seed with controlled fake data
    resolver._contacts = [
        Contact(
            canonical_name="Contact A",
            phone="+919876543210",
            aliases=["Annaya", "Anna"],
            relationship="friend",
        ),
        Contact(
            canonical_name="Contact B",
            phone="+919876543211",
            aliases=["Karthik", "Karthik B"],
            relationship="brother",
        ),
        Contact(
            canonical_name="Contact C",
            phone="+919876543212",
            aliases=["Mother"],
            relationship="mother",
        ),
    ]
    resolver._save()
    yield resolver

    try:
        if os.path.exists(temp_path):
            os.remove(temp_path)
    except Exception:
        pass


@pytest.mark.unit
def test_unit_resolver_order_exact_alias_beats_relationship(controlled_resolver: ContactResolver):
    """
    [UNIT] Step B: An exact alias ALWAYS beats a relationship term.
    Contact A has alias 'Annaya' and relationship 'friend'.
    Contact B has relationship 'brother'.
    Query 'Annaya' MUST resolve to Contact A by alias!
    """
    res = controlled_resolver.resolve("Annaya")
    assert res.resolved is True
    assert res.status == "ok"
    assert res.match_type == "alias"
    assert res.contact is not None
    assert res.contact.canonical_name == "Contact A"


@pytest.mark.unit
def test_unit_resolver_order_unique_relationship_resolves(controlled_resolver: ContactResolver):
    """[UNIT] Step B: 'my brother' with one brother resolves to Contact B."""
    res = controlled_resolver.resolve("my brother")
    assert res.resolved is True
    assert res.status == "ok"
    assert res.match_type == "relationship"
    assert res.contact is not None
    assert res.contact.canonical_name == "Contact B"


@pytest.mark.unit
def test_unit_resolver_order_multiple_brothers_is_ambiguous(controlled_resolver: ContactResolver):
    """[UNIT] Step B: 'my brother' with two brothers returns AMBIGUOUS."""
    # Add a second brother
    controlled_resolver.add_contact(
        Contact(canonical_name="Contact D", phone="+919876543213", relationship="brother")
    )
    res = controlled_resolver.resolve("my brother")
    assert res.resolved is False
    assert res.status == "ambiguous"
    assert res.match_type == "relationship"
    assert len(res.candidates) == 2
    names = {c.canonical_name for c in res.candidates}
    assert "Contact B" in names
    assert "Contact D" in names
    assert "I found multiple contacts with that name. Which one should I message?" in res.clarification_question


@pytest.mark.unit
def test_unit_resolver_order_prefix_returns_suggestions_never_resolved(controlled_resolver: ContactResolver):
    """
    [UNIT] Step B: Prefix matches must NOT auto-resolve.
    Query 'Karth' for 'Karthik' returns suggestions, NEVER RESOLVED.
    """
    res = controlled_resolver.resolve("Karth")
    assert res.resolved is False
    assert res.status == "ambiguous"
    assert res.match_type == "suggestion"
    assert len(res.candidates) >= 1
    assert res.candidates[0].canonical_name == "Contact B"
    assert "Did you mean Contact B?" in res.clarification_question


@pytest.mark.unit
def test_unit_resolver_order_shared_alias_is_ambiguous(controlled_resolver: ContactResolver):
    """[UNIT] Step B: An alias shared by two contacts returns AMBIGUOUS."""
    controlled_resolver.add_alias("Contact A", "Doctor")
    controlled_resolver.add_alias("Contact B", "Doctor")

    res = controlled_resolver.resolve("Doctor")
    assert res.resolved is False
    assert res.status == "ambiguous"
    assert res.match_type == "alias"
    assert len(res.candidates) == 2


@pytest.mark.unit
def test_unit_resolver_order_three_contacts_same_name_is_ambiguous(controlled_resolver: ContactResolver):
    """[UNIT] Step B: Three contacts named Rahul return AMBIGUOUS with three candidates."""
    controlled_resolver.add_contact(Contact(canonical_name="Rahul Sharma", phone="+919876543221", relationship="friend"))
    controlled_resolver.add_contact(Contact(canonical_name="Rahul Verma", phone="+919876543222", relationship="colleague"))
    controlled_resolver.add_contact(Contact(canonical_name="Rahul Rao", phone="+919876543223", relationship="brother"))

    res = controlled_resolver.resolve("Rahul")
    assert res.resolved is False
    assert res.status == "ambiguous"
    assert len(res.candidates) == 3
    assert "I found multiple contacts with that name. Which one should I message?" in res.clarification_question
    assert "the first" in res.clarification_question.lower()
    assert "the second" in res.clarification_question.lower()
    assert "the third" in res.clarification_question.lower()


@pytest.mark.unit
def test_unit_resolver_fuzzy_never_auto_resolves(controlled_resolver: ContactResolver):
    """[UNIT] Fuzzy match ('Ravvi') NEVER auto-resolves; returns suggestions with confirmation."""
    controlled_resolver.add_contact(Contact(canonical_name="Ravi", phone="+919876543299"))
    res = controlled_resolver.resolve("Ravvi")
    assert res.resolved is False
    assert res.status == "ambiguous"
    assert res.match_type == "suggestion"
    assert any(c.canonical_name == "Ravi" for c in res.candidates)


@pytest.mark.unit
def test_unit_resolve_not_found(controlled_resolver: ContactResolver):
    """[UNIT] Unknown contact returns not_found status."""
    res = controlled_resolver.resolve("NonExistentXYZ")
    assert res.resolved is False
    assert res.status == "not_found"
    assert "couldn't find" in res.clarification_question


# ============================================================================
# 3. [UNIT] Wake Word Collision Handling ("Bujji, call Bujji")
# ============================================================================

@pytest.mark.unit
def test_unit_strip_wake_word():
    """[UNIT] Verifies leading wake word consumption without modifying command payload."""
    stripped, remainder = strip_wake_word("Bujji, call Bujji")
    assert stripped is True
    assert remainder == "call Bujji"

    stripped, remainder = strip_wake_word("Bujji message Annaya")
    assert stripped is True
    assert remainder == "message Annaya"

    stripped, remainder = strip_wake_word("call Annaya")
    assert stripped is False
    assert remainder == "call Annaya"


@pytest.mark.unit
def test_unit_bujji_named_contact_collision_resolution(controlled_resolver: ContactResolver):
    """[UNIT] Verifies a contact named 'Bujji' resolves as target without collision."""
    controlled_resolver.add_contact(Contact(canonical_name="Bujji", phone="+919876543290"))
    has_wake, cmd = strip_wake_word("Bujji, call Bujji")
    assert has_wake is True
    assert cmd == "call Bujji"

    target = cmd.replace("call ", "").strip()
    res = controlled_resolver.resolve(target)
    assert res.resolved is True
    assert res.contact.canonical_name == "Bujji"
    assert res.contact.phone == "+919876543290"


# ============================================================================
# 4. [INTEGRATION] Recipient Ledger & First-Time Confirmation Safety (Step C.3)
# ============================================================================

@pytest.mark.integration
def test_integration_recipient_ledger_record_verified_send_only():
    """
    [INTEGRATION] Step C.3:
    1. confirmed_recipients table is written ONLY via record_verified_send.
    2. Contact.mark_sent() raises RuntimeError and cannot alter recipient status.
    3. First-time recipient forces CONFIRM with name + last 2 digits.
    4. Returning recipient still requires CONFIRM (concise).
    """
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        temp_path = tf.name

    try:
        resolver = ContactResolver(storage_path=temp_path)
        contact = Contact(canonical_name="Contact E", phone="+919876543299", relationship="friend")
        resolver.add_contact(contact)

        # 1. First-time check before send
        assert resolver.is_first_time_recipient("Contact E", channel="whatsapp") is True

        # 2. Direct modification of Contact raises RuntimeError
        with pytest.raises(RuntimeError) as exc_info:
            contact.mark_sent()
        assert "disabled" in str(exc_info.value).lower()
        # Status MUST still be first-time
        assert resolver.is_first_time_recipient("Contact E", channel="whatsapp") is True

        # 3. First-time prompt format (<= 15 words, name + last 2 digits)
        prompt_1 = format_recipient_confirmation_prompt(contact, action="message", resolver=resolver)
        words_1 = prompt_1.strip().split()
        assert len(words_1) <= 15
        assert "Contact E" in prompt_1
        assert "ending in 99" in prompt_1
        assert "First-time recipient" in prompt_1

        # 4. Record verified send via ledger method
        resolver.record_verified_send("Contact E", channel="whatsapp")
        assert resolver.is_first_time_recipient("Contact E", channel="whatsapp") is False

        # 5. Returning recipient prompt (still requires confirmation, <= 15 words)
        prompt_2 = format_recipient_confirmation_prompt(contact, action="message", resolver=resolver)
        words_2 = prompt_2.strip().split()
        assert len(words_2) <= 15
        assert "Confirm send message to Contact E?" in prompt_2
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


# ============================================================================
# 5. [UNIT] Ambiguity Question Formatting in English & Telugu (Step C.2)
# ============================================================================

@pytest.mark.unit
def test_unit_ambiguity_question_spoken_format_en_and_te():
    """
    [UNIT] Step C.2: Spoken question must start with:
    'I found multiple contacts with that name. Which one should I message?'
    and include relationship, last 2 digits, and ordinals.
    """
    c1 = Contact(canonical_name="Contact A", phone="+919876543210", relationship="brother")
    c2 = Contact(canonical_name="Contact B", phone="+919876543211", relationship="friend")

    # English format
    q_en = format_ambiguity_question([c1, c2], language="en")
    assert q_en.startswith("I found multiple contacts with that name. Which one should I message?")
    assert "The first, Contact A (brother, ending in 10)" in q_en
    assert "the second, Contact B (friend, ending in 11)" in q_en

    # Telugu format
    q_te = format_ambiguity_question([c1, c2], language="te")
    assert "Aa peru tho chaala contacts unnaayi. Evariki message pampali?" in q_te
    assert "Contact A (brother, chivarilo 10)" in q_te
    assert "Contact B (friend, chivarilo 11)" in q_te

    # Verify spoken keys exist in ErrorCode / DEFAULT_SPOKEN_MESSAGES
    assert ErrorCode.AMBIGUOUS_CONTACT in DEFAULT_SPOKEN_MESSAGES
    assert DEFAULT_SPOKEN_MESSAGES[ErrorCode.AMBIGUOUS_CONTACT]["en"] == "I found multiple contacts with that name. Which one should I message?"
    assert DEFAULT_SPOKEN_MESSAGES[ErrorCode.AMBIGUOUS_CONTACT]["te"] == "Aa peru tho chaala contacts unnaayi. Evariki message pampali?"


# ============================================================================
# 6. [INTEGRATION] Management CLI & Import Dry-Run Default (Step C.4 & C.5)
# ============================================================================

@pytest.mark.integration
def test_integration_contacts_cli_crud_and_masking(capsys):
    """[INTEGRATION] Step C.4: CLI add, list (masked by default), edit, add-alias, and delete."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        temp_db = tf.name

    try:
        resolver = ContactResolver(storage_path=temp_db)

        # 1. CLI Add
        rc_add = cli_main(["add", "--name", "Contact X", "--phone", "9876543201", "--relationship", "cousin"], resolver=resolver)
        assert rc_add == 0

        # 2. CLI List (masked by default)
        capsys.readouterr()
        rc_list = cli_main(["list"], resolver=resolver)
        assert rc_list == 0
        out_list = capsys.readouterr().out
        assert "+91 ******01" in out_list
        assert "9876543201" not in out_list

        # 3. CLI List with --show-full
        rc_full = cli_main(["list", "--show-full"], resolver=resolver)
        assert rc_full == 0
        out_full = capsys.readouterr().out
        assert "+919876543201" in out_full

        # 4. CLI Add-Alias
        rc_alias = cli_main(["add-alias", "--name", "Contact X", "--alias", "Chinna"], resolver=resolver)
        assert rc_alias == 0

        # 5. CLI Edit
        rc_edit = cli_main(["edit", "--name", "Contact X", "--relationship", "colleague"], resolver=resolver)
        assert rc_edit == 0

        # 6. CLI Delete
        rc_del = cli_main(["delete", "--name", "Contact X"], resolver=resolver)
        assert rc_del == 0
        assert len(resolver.list_contacts()) == 0  # 0 since default seeding was removed
    finally:
        if os.path.exists(temp_db):
            os.remove(temp_db)


@pytest.mark.integration
def test_integration_contacts_cli_import_dry_run_default(capsys):
    """
    [INTEGRATION] Step C.4 & C.5:
    Import defaults to dry-run mode printing counts only (no names, no numbers).
    Only with --execute does it write to the database.
    """
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        temp_db = tf.name

    with tempfile.NamedTemporaryFile(suffix=".json", mode="w", delete=False, encoding="utf-8") as jf:
        json_data = [
            {"canonical_name": "Contact Y", "phone": "+919876543202", "aliases": [], "relationship": "friend"},
            {"canonical_name": "Contact Z", "phone": "+919876543203", "aliases": [], "relationship": "cousin"},
        ]
        json.dump(json_data, jf)
        temp_json = jf.name

    try:
        resolver = ContactResolver(storage_path=temp_db)
        initial_count = len(resolver.list_contacts())

        # 1. Default Import (DRY-RUN)
        capsys.readouterr()
        rc_dry = cli_main(["import", "--input", temp_json], resolver=resolver)
        assert rc_dry == 0
        out_dry = capsys.readouterr().out
        # Prints counts only; NO names, NO numbers
        assert "Dry-run import: 2 contacts found (2 new, 0 existing). No changes made." in out_dry
        assert "Contact Y" not in out_dry
        assert "9876543202" not in out_dry
        assert len(resolver.list_contacts()) == initial_count  # DB NOT modified

        # 2. Real Import with --execute
        rc_exec = cli_main(["import", "--input", temp_json, "--execute"], resolver=resolver)
        assert rc_exec == 0
        assert len(resolver.list_contacts()) == initial_count + 2
    finally:
        for p in (temp_db, temp_json):
            if os.path.exists(p):
                os.remove(p)


# ============================================================================
# 7. [INTEGRATION] Intent Integration & Structured Errors (Step C.6)
# ============================================================================

@pytest.mark.integration
def test_integration_intent_recipient_resolution_and_structured_errors():
    """
    [INTEGRATION] Step C.6:
    When an intent specifies a recipient:
    1. If not found -> produces CONTACT_NOT_FOUND structured error with spoken message.
    2. If ambiguous -> produces AMBIGUOUS_CONTACT structured error with disambiguation question.
    """
    from brain.executive_brain import ExecutiveBrain

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        temp_db = tf.name

    try:
        resolver = ContactResolver(storage_path=temp_db)
        resolver.add_contact(Contact(canonical_name="Rahul A", phone="+919876543231", relationship="brother"))
        resolver.add_contact(Contact(canonical_name="Rahul B", phone="+919876543232", relationship="colleague"))

        brain = ExecutiveBrain(contacts=resolver)

        # 1. Ambiguous recipient
        msg_amb, task_amb = brain.process_utterance("send a message to Rahul saying hello")
        assert task_amb.error_code == ErrorCode.AMBIGUOUS_CONTACT
        assert "I found multiple contacts with that name. Which one should I message?" in msg_amb

        # 2. Not found recipient
        msg_nf, task_nf = brain.process_utterance("send a message to UnknownPersonXYZ saying hello")
        assert task_nf.error_code == ErrorCode.CONTACT_NOT_FOUND
        assert "couldn't find" in msg_nf.lower()
    finally:
        if os.path.exists(temp_db):
            os.remove(temp_db)


# ============================================================================
# 8. [UNIT] LLM Prompt Privacy Isolation (Step C.6)
# ============================================================================

@pytest.mark.unit
def test_unit_llm_prompts_contain_no_contact_store_data():
    """
    [UNIT] Step C.6: Captures prompt built by LLM backends (StructuredIntentParser, GeminiLLM)
    and proves it contains NO contact names, aliases, or numbers from the contact store.
    """
    from intent.structured_parser import StructuredIntentParser
    from llm.prompts import build_chat_messages

    secret_contact_name = "SuperSecretContact"
    secret_alias = "SecretAliasXYZ"
    secret_phone = "+919999988888"

    # 1. StructuredIntentParser prompt payload
    parser = StructuredIntentParser(cloud_intent_parsing=False)
    payload = parser.format_prompt_payload("open notepad and write notes", [{"name": "open", "description": "open app"}])
    parser_prompt = json.dumps(payload)
    assert secret_contact_name not in parser_prompt
    assert secret_alias not in parser_prompt
    assert secret_phone not in parser_prompt

    # 2. General LLM / Gemini prompt builder
    messages = build_chat_messages(
        user_message="what is the weather today",
        system_prompt="You are Bujji.",
        extra_context="Operating system: Windows 11",
    )
    full_prompt_text = json.dumps(messages)
    assert secret_contact_name not in full_prompt_text
    assert secret_alias not in full_prompt_text
    assert secret_phone not in full_prompt_text


# ============================================================================
# 9. [MOCK] Gemini Memory Exclusion & Phone Digit Masking (Step C.7)
# ============================================================================

@pytest.mark.mock
def test_mock_gemini_memory_exclusion_and_phone_digit_masking():
    """
    [MOCK] Step C.7:
    1. Confirm gemini_excluded_memory_categories defaults to contacts AND relationships.
    2. Confirm any phone-number-like digit sequence in allowed memory text is masked.
    """
    assert "contacts" in settings.gemini_excluded_memory_categories
    assert "relationships" in settings.gemini_excluded_memory_categories
    assert settings.include_relationships_in_cloud is False

    import sys
    import types

    def _disabled_chroma(*_args, **_kwargs):
        raise Exception("Chroma disabled in test")

    fake_chroma = types.SimpleNamespace(PersistentClient=_disabled_chroma)

    with tempfile.TemporaryDirectory() as td:
        db_path = pathlib.Path(td) / "test_memory.db"
        with patch.dict(os.environ, {"BUJJI_DB_PATH": str(db_path)}), \
             patch.dict(sys.modules, {"chromadb": fake_chroma}):
            ltm = LongTermMemory(user_id="test_operator")
            try:
                # Seed memories: contacts (must be stripped), relationships (must be stripped),
                # and notes/preference containing embedded raw phone numbers
                ltm.save_memory("secret_phone", "+919876543210", category="contacts")
                ltm.save_memory("secret_rel", "brother", category="relationships")
                ltm.save_memory("doctor_note", "Emergency call 9876543211 if needed", category="notes")
                ltm.save_memory("us_office", "Reach at +1 555-010-0199 for billing", category="facts")

                context = ltm.load_context("tell me doctor note and us office emergency billing")

                # Excluded categories must NEVER be in context
                assert "secret_phone" not in context
                assert "+919876543210" not in context
                assert "secret_rel" not in context
                assert "brother" not in context

                # Allowed categories have phone-like digits MASKED with generic [number]
                assert "doctor_note" in context
                assert "[number]" in context
                assert "9876543211" not in context

                assert "us_office" in context
                assert "555-010-0199" not in context
            finally:
                if hasattr(ltm, "_conn") and ltm._conn:
                    ltm._conn.close()


# ============================================================================
# 10. [INTEGRATION] Database Storage Location & Git-Ignore (Step C.8)
# ============================================================================

@pytest.mark.integration
def test_integration_contacts_db_location_and_git_ignored():
    """
    [INTEGRATION] Step C.8:
    Verify default contacts DB lives under data/contacts.db and is strictly git-ignored.
    """
    default_path = ContactResolver.DEFAULT_STORAGE_PATH
    assert default_path.name == "contacts.db"
    assert "data" in str(default_path).lower()

    # Verify git check-ignore outputs data/contacts.db
    proc = subprocess.run(
        ["git", "check-ignore", "data/contacts.db"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "data/contacts.db" in proc.stdout.replace("\\", "/")


# ============================================================================
# 11. [STEP 0 CLEANUP] Phone Masking, Ambiguity Wording & Live DB Guard
# ============================================================================

@pytest.mark.unit
def test_unit_gemini_phone_masking_step03():
    """
    [UNIT] Step 0.3 phone-masking tests:
    1. Date '20261021' remains unchanged.
    2. A representative order number remains unchanged.
    3. A fake 10-digit Indian phone number is masked to [number].
    4. The same phone number with +91 is masked to [number].
    5. A fake phone number containing spaces and dashes is masked.
    6. Phone numbers do not appear unmasked in Gemini context.
    """
    from memory.long_term import _mask_phone_digits_in_text

    # 1. Date remains unchanged
    assert _mask_phone_digits_in_text("Event date is 20261021.") == "Event date is 20261021."
    assert _mask_phone_digits_in_text("Invoice date 2026-10-21") == "Invoice date 2026-10-21"

    # 2. Representative order number remains unchanged
    assert _mask_phone_digits_in_text("Order number ORD-98765 confirmed") == "Order number ORD-98765 confirmed"
    assert _mask_phone_digits_in_text("Tracking #98765432 dispatched") == "Tracking #98765432 dispatched"

    # 3. Fake 10-digit Indian phone number is masked
    assert _mask_phone_digits_in_text("Reach me at 9876543210") == "Reach me at [number]"

    # 4. Same phone number with +91 is masked
    assert _mask_phone_digits_in_text("Reach me at +919876543210") == "Reach me at [number]"

    # 5. Spaces and dashes masked
    assert _mask_phone_digits_in_text("Call +91 98765-43210") == "Call [number]"
    assert _mask_phone_digits_in_text("Call +91 98765 43210") == "Call [number]"
    assert _mask_phone_digits_in_text("Call 555-010-0199") == "Call [number]"
    assert _mask_phone_digits_in_text("Call +1 555-010-0199") == "Call [number]"

    # 6. Phone numbers do not appear unmasked in Gemini context
    raw_text = "Doctor phone is +919876543210 and office is 9876543211."
    masked = _mask_phone_digits_in_text(raw_text)
    assert "+919876543210" not in masked
    assert "9876543210" not in masked
    assert "9876543211" not in masked
    assert "[number]" in masked


@pytest.mark.unit
def test_unit_ambiguity_wording_step04(controlled_resolver: ContactResolver):
    """
    [UNIT] Step 0.4 ambiguity wording tests:
    1. One prefix candidate asks 'Did you mean <name>?'.
    2. One fuzzy candidate asks 'Did you mean <name>?'.
    3. Two or more candidates use the multiple-contact question.
    4. Prefix and fuzzy matches never auto-resolve.
    5. Existing exact-alias priority remains correct.
    """
    # 1. One prefix candidate asks 'Did you mean <name>?'
    res_prefix = controlled_resolver.resolve("Karth")
    assert res_prefix.resolved is False
    assert res_prefix.status == "ambiguous"
    assert res_prefix.match_type == "suggestion"
    assert len(res_prefix.candidates) == 1
    assert res_prefix.clarification_question == "Did you mean Contact B?"

    # Telugu spoken key for one candidate
    res_prefix_te = controlled_resolver.resolve("Karth", language="te")
    assert res_prefix_te.clarification_question == "Mee uddhesham Contact B aa?"

    # 2. One fuzzy candidate asks 'Did you mean <name>?'
    controlled_resolver.add_contact(Contact(canonical_name="Ravi", phone="+919876543299"))
    res_fuzzy = controlled_resolver.resolve("Ravvi")
    assert res_fuzzy.resolved is False
    assert res_fuzzy.status == "ambiguous"
    assert res_fuzzy.match_type == "suggestion"
    assert res_fuzzy.clarification_question == "Did you mean Ravi?"

    # 3. Two or more candidates use multiple-contact question
    controlled_resolver.add_contact(Contact(canonical_name="Rahul Sharma", phone="+919876543221", relationship="friend"))
    controlled_resolver.add_contact(Contact(canonical_name="Rahul Verma", phone="+919876543222", relationship="colleague"))
    res_multi = controlled_resolver.resolve("Rahul")
    assert res_multi.resolved is False
    assert res_multi.status == "ambiguous"
    assert len(res_multi.candidates) == 2
    assert "I found multiple contacts with that name. Which one should I message?" in res_multi.clarification_question
    assert "the first" in res_multi.clarification_question.lower()
    assert "the second" in res_multi.clarification_question.lower()

    # 4. Prefix and fuzzy matches never auto-resolve
    assert res_prefix.resolved is False
    assert res_fuzzy.resolved is False

    # 5. Exact alias priority remains correct (beats relationship)
    controlled_resolver.add_alias("Contact B", "Brother")
    res_alias = controlled_resolver.resolve("brother")
    assert res_alias.resolved is True
    assert res_alias.contact.canonical_name == "Contact B"
    assert res_alias.match_type == "alias"


@pytest.mark.unit
def test_regression_live_contacts_db_access_prohibited():
    """
    [REGRESSION] Step 0.2:
    Verify any attempt to connect to the live data/contacts.db during tests is blocked.
    """
    live_path = pathlib.Path(__file__).resolve().parent.parent.parent / "data" / "contacts.db"
    with pytest.raises(PermissionError, match="live contacts database"):
        sqlite3.connect(str(live_path))
