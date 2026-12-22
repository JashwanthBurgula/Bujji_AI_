"""
backend/tests/test_phase1_skeleton.py -- Comprehensive verification for Phase 1 Core Skeleton.

Tests:
1. TaskState model, lifecycle transitions, step tracking.
2. SQLite task_outcomes append-only persistence with PII and message body masking.
3. Strongly-typed BujjiError hierarchy, bilingual spoken messages, and exception conversion.
4. Contextual Task-ID logging and PII / secret redaction filter.
5. PermissionPolicy tiers (SAFE, MODERATE, HIGH_IMPACT), context elevation, and fail-closed secrets.
6. VoiceConfirmationGate prompt formatting (<= 15 words), bilingual spoken yes/no, Enter/Esc, and echo suppression.
7. StructuredIntentParser privacy isolation (zero contacts/phones/memories) and cloud_intent_parsing flag enforcement.
8. Non-regression of existing components.
"""
from __future__ import annotations

import logging
import os
import pathlib
import sys
import tempfile
import time
from unittest.mock import MagicMock, patch
import pytest

_BACKEND = pathlib.Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
import env_setup  # noqa: F401

from core.task_state import TaskState, TaskStatus, TaskOutcomeStore, sanitize_for_storage
from core.errors import (
    ErrorCode,
    BujjiError,
    ToolNotFoundError,
    InvalidArgumentsError,
    ConfirmationTimeoutError,
    ConfirmationDeniedError,
    ApplicationNotFoundError,
    ModelUnavailableError,
    SecurityViolationError,
    convert_exception_to_error,
)
from core.logger import get_current_task_id, set_current_task_id, TaskIDFilter
from security.redaction import PIIRedactionFilter, redact_text
from security.permissions import (
    PermissionPolicy,
    PermissionTier,
    PermissionResult,
    validate_secret_fail_closed,
)
from security.confirmation import (
    VoiceConfirmationGate,
    echo_suppression,
    is_tts_active,
)
from intent.structured_parser import (
    StructuredIntentParser,
    StructuredIntentResult,
)


# ============================================================================
# 1. TaskState & SQLite Persistence Tests
# ============================================================================

def test_task_state_lifecycle():
    task = TaskState(raw_utterance="Open Notepad")
    assert task.status == TaskStatus.PENDING
    assert task.task_id is not None
    assert len(task.steps) == 0

    task.transition_to(TaskStatus.RUNNING)
    assert task.status == TaskStatus.RUNNING

    step = task.add_step("launch_app", "desktop.open", {"app": "notepad"})
    assert len(task.steps) == 1
    assert step.status == "pending"

    step.complete(success=True, details={"pid": 1234})
    assert step.status == "succeeded"
    assert step.duration_ms >= 0.0

    task.transition_to(TaskStatus.SUCCEEDED)
    assert task.status == TaskStatus.SUCCEEDED


def test_task_outcome_sqlite_privacy_masking():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = pathlib.Path(tmpdir) / "test_outcomes.db"
        store = TaskOutcomeStore(db_path=db_path)

        # Raw utterance containing phone number and message body
        raw = "Message 'Meet me at the station' to +919876543210 on WhatsApp"
        task = TaskState(raw_utterance=raw, intent="comms.send_whatsapp")
        task.transition_to(TaskStatus.SUCCEEDED)
        task.verification_result = "verified"
        task.user_correction = "no, send to Rahul"

        store.record_outcome(task, execution_duration_ms=120)

        record = store.get_outcome(task.task_id)
        assert record is not None
        assert record["task_id"] == task.task_id
        assert record["intent"] == "comms.send_whatsapp"
        assert record["status"] == "succeeded"
        assert record["verification_result"] == "verified"
        assert record["user_correction"] == "no, send to Rahul"

        # Verify privacy: Raw phone number and quoted message text MUST NOT appear
        stored_utterance = record["raw_utterance"]
        assert "+919876543210" not in stored_utterance
        assert "******10" in stored_utterance
        assert "Meet me at the station" not in stored_utterance
        assert "[message]" in stored_utterance


# ============================================================================
# 2. Typed Errors & Exception Conversion Tests
# ============================================================================

def test_bujji_error_bilingual_spoken_messages():
    err = ApplicationNotFoundError("Notepad executable missing")
    assert err.code == ErrorCode.APPLICATION_NOT_FOUND
    assert not err.recoverable

    # Localized spoken message checks
    en_spoken = err.get_spoken_message("en")
    te_spoken = err.get_spoken_message("te")
    assert "dorakaledu" in te_spoken
    assert "application" in en_spoken.lower()


def test_convert_exception_to_error():
    # TimeoutError -> ActionTimeoutError
    te = TimeoutError("Network connection dropped")
    err_t = convert_exception_to_error(te)
    assert err_t.code == ErrorCode.ACTION_TIMEOUT
    assert err_t.recoverable

    # FileNotFoundError -> ApplicationNotFoundError
    fe = FileNotFoundError("notepad.exe not found")
    err_f = convert_exception_to_error(fe)
    assert err_f.code == ErrorCode.APPLICATION_NOT_FOUND

    # Generic unhandled exception -> UnexpectedError (never crashes)
    ve = ValueError("Invalid matrix dimension")
    err_u = convert_exception_to_error(ve, context={"module": "calculator"})
    assert err_u.code == ErrorCode.UNEXPECTED_ERROR
    assert err_u.details["original_type"] == "ValueError"
    assert err_u.details["context"]["module"] == "calculator"


# ============================================================================
# 3. Task-ID Logging & PII Redaction Filter Tests
# ============================================================================

def test_task_id_context_propagation():
    set_current_task_id("task-12345-uuid")
    assert get_current_task_id() == "task-12345-uuid"

    record = logging.LogRecord("test", logging.INFO, "", 0, "Test log message", (), None)
    filter_ = TaskIDFilter()
    filter_.filter(record)
    assert getattr(record, "task_id", None) == "task-12345-uuid"

    set_current_task_id("system")
    assert get_current_task_id() == "system"


def test_pii_redaction_phone_numbers_and_secrets():
    # Phone number masking
    text_with_phone = "Calling contact at +919876543210 right now"
    redacted = redact_text(text_with_phone)
    assert "+919876543210" not in redacted
    assert "+91 ******10" in redacted

    # Secret masking: Bearer token, Gemini key, Groq key, GH token, password
    secret_text = (
        "Authorization: Bearer my_secret_token_abc123 "
        "password='secret_pwd_456' "
        "api-key=abcdef123456 "
        "gsk_1234567890abcdefghij12345 "
        "ghp_1234567890abcdefghij12345"
    )
    redacted_sec = redact_text(secret_text)
    assert "my_secret_token_abc123" not in redacted_sec
    assert "secret_pwd_456" not in redacted_sec
    assert "abcdef123456" not in redacted_sec
    assert "gsk_1234567890abcdefghij12345" not in redacted_sec
    assert "ghp_1234567890abcdefghij12345" not in redacted_sec
    assert "[REDACTED]" in redacted_sec

    # URL-encoded message text masking
    uri_log = "Launching whatsapp://send?phone=+919876543210&text=Secret%20Hello"
    redacted_uri = redact_text(uri_log)
    assert "Secret%20Hello" not in redacted_uri
    assert "text=[REDACTED]" in redacted_uri


def test_pii_redaction_message_body_at_info_level():
    # Message body in INFO log must be masked
    msg_log = "Sending message: 'Secret personal notes for my eyes only' to contact"
    redacted_info = redact_text(msg_log, level=logging.INFO)
    assert "Secret personal notes" not in redacted_info
    assert "[message body masked, len=" in redacted_info

    # Message body preserved in DEBUG log
    redacted_debug = redact_text(msg_log, level=logging.DEBUG)
    assert "Secret personal notes for my eyes only" in redacted_debug


# ============================================================================
# 4. Permission Policy & Fail-Closed Secrets Tests
# ============================================================================

def test_permission_policy_tiers():
    policy = PermissionPolicy()

    # SAFE tier -> ALLOW
    assert policy.check("launch_app") == PermissionResult.ALLOW
    assert policy.check("get_time") == PermissionResult.ALLOW
    assert policy.check("calculate") == PermissionResult.ALLOW

    # MODERATE tier -> CONFIRM
    assert policy.check("whatsapp_send_message") == PermissionResult.CONFIRM
    assert policy.check("initiate_call") == PermissionResult.CONFIRM
    assert policy.check("type_chat_prompt") == PermissionResult.CONFIRM

    # Context elevation: Antigravity typing without submit = MODERATE, with submit = HIGH_IMPACT
    assert policy.get_tier("type_ide_prompt", context={"submit": False}) == PermissionTier.MODERATE
    assert policy.get_tier("type_ide_prompt", context={"submit": True}) == PermissionTier.HIGH_IMPACT
    assert policy.check("type_ide_prompt", context={"submit": True}) == PermissionResult.CONFIRM

    # HIGH_IMPACT tier -> CONFIRM
    assert policy.check("delete_file") == PermissionResult.CONFIRM
    assert policy.check("git_reset") == PermissionResult.CONFIRM

    # Unknown tool -> DENY
    assert policy.check("arbitrary_unknown_exploit") == PermissionResult.DENY


def test_fail_closed_secret_validation():
    # Insecure default placeholder must raise SecurityViolationError
    with pytest.raises(SecurityViolationError):
        validate_secret_fail_closed("JWT_SECRET_KEY", "change-this-jwt-secret-in-production")

    with pytest.raises(SecurityViolationError):
        validate_secret_fail_closed("ADMIN_SECRET_KEY", "")

    # Valid non-placeholder secret succeeds
    valid_key = "a_very_secure_randomly_rotated_secret_key_987654"
    assert validate_secret_fail_closed("JWT_SECRET_KEY", valid_key) == valid_key


# ============================================================================
# 5. Voice Confirmation Gate & Echo Suppression Tests
# ============================================================================

def test_voice_confirmation_prompt_formatting():
    gate = VoiceConfirmationGate()

    prompt1 = gate.format_confirmation_prompt("whatsapp_send_message", target="Annaya")
    assert prompt1 == "Send message to Annaya on WhatsApp. Confirm?"
    assert len(prompt1.split()) <= 15

    prompt2 = gate.format_confirmation_prompt("type_chat_prompt", target="Claude")
    assert prompt2 == "Type prompt into Claude. Confirm?"
    assert len(prompt2.split()) <= 15

    prompt3 = gate.format_confirmation_prompt("submit_ide_prompt", target="Antigravity")
    assert prompt3 == "Submit prompt in Antigravity. Confirm?"
    assert len(prompt3.split()) <= 15


def test_voice_confirmation_responses():
    gate = VoiceConfirmationGate()

    # Affirmative English and Telugu
    assert gate.evaluate_spoken_response("yes") is True
    assert gate.evaluate_spoken_response("Sure, proceed") is True
    assert gate.evaluate_spoken_response("avunu") is True
    assert gate.evaluate_spoken_response("sare") is True
    assert gate.evaluate_spoken_response("ha") is True

    # Negative English and Telugu
    assert gate.evaluate_spoken_response("no") is False
    assert gate.evaluate_spoken_response("cancel that") is False
    assert gate.evaluate_spoken_response("oddu") is False
    assert gate.evaluate_spoken_response("vaddu") is False

    # Ambiguous or silence defaults to False (cancellation)
    assert gate.evaluate_spoken_response("") is False
    assert gate.evaluate_spoken_response(None) is False
    assert gate.evaluate_spoken_response("maybe tomorrow") is False


def test_keyboard_confirmation_fallback():
    gate = VoiceConfirmationGate()
    assert gate.evaluate_keyboard_response("Enter") is True
    assert gate.evaluate_keyboard_response("Return") is True
    assert gate.evaluate_keyboard_response("Esc") is False
    assert gate.evaluate_keyboard_response("Escape") is False
    assert gate.evaluate_keyboard_response("Space") is False


def test_echo_suppression_context():
    assert is_tts_active() is False
    with echo_suppression():
        assert is_tts_active() is True
    assert is_tts_active() is False


# ============================================================================
# 6. Structured Intent Parser & Privacy Isolation Tests
# ============================================================================

def test_structured_intent_parser_privacy_payload():
    parser = StructuredIntentParser(cloud_intent_parsing=False)
    schemas = [{"name": "launch_app", "description": "Launch an app"}]

    payload = parser.format_prompt_payload("Open Notepad", schemas)

    # Verify payload only contains utterance, schemas, and system instructions
    assert set(payload.keys()) == {"system_prompt", "tool_schemas", "utterance"}
    assert payload["utterance"] == "Open Notepad"

    # Strictly verify NO contact details, phone numbers, or memory facts exist
    serialized = str(payload).lower()
    for forbidden in ["phone", "contact", "memory", "things i know about you", "+91"]:
        assert forbidden not in serialized, f"Forbidden privacy item '{forbidden}' found in prompt payload!"


def test_structured_intent_parser_cloud_intent_flag_enforcement():
    # When cloud_intent_parsing is False and Ollama is unavailable, must raise ModelUnavailableError
    parser = StructuredIntentParser(cloud_intent_parsing=False, ollama_host="http://localhost:99999")

    with patch.object(parser, "_call_ollama", side_effect=ModelUnavailableError("Offline")):
        with pytest.raises(ModelUnavailableError) as exc_info:
            parser.parse("Open Calculator")
        assert "cloud_intent_parsing is disabled" in str(exc_info.value)


def test_structured_intent_parser_successful_parse():
    parser = StructuredIntentParser(cloud_intent_parsing=False)
    mock_json = '{"tool_name": "action_engine", "action": "open_app", "parameters": {"app": "notepad"}, "confidence": 0.95}'

    with patch.object(parser, "_call_ollama", return_value=mock_json):
        result = parser.parse("Open Notepad")
        assert result.tool_name == "action_engine"
        assert result.action == "open_app"
        assert result.parameters["app"] == "notepad"
        assert result.confidence == 0.95
        assert result.provider_used == "ollama"
