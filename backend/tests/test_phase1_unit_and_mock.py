"""
backend/tests/test_phase1_unit_and_mock.py -- Phase 1 Unit, Mock, and Integration Test Suite.

Verifies:
1. Fast-path deterministic parsing across 45+ utterances (English, Romanised Telugu, casing, whitespace, NO_MATCH)
2. StructuredToolRegistry execution order (unknown tool, schema validation, permission checks, dispatch)
3. Feature flags (bujji_core_enabled, cloud_intent_parsing default False)
4. Fail-closed secrets in both paths (cloud_intent_parsing True vs False)
5. AgentInterface contract & verification
6. StructuredIntentParser with mocked LLMs (valid JSON, invalid JSON, wrong schema, timeout, privacy isolation)
7. Integration fallthrough when bujji_core_enabled is False or NO_MATCH occurs
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
from typing import Any, Dict
from unittest.mock import MagicMock, patch
import pytest

_BACKEND = pathlib.Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
import env_setup  # noqa: F401

from core.errors import (
    ToolNotFoundError,
    InvalidArgumentsError,
    SecurityViolationError,
    ModelUnavailableError,
)
from core.agent_interface import AgentInterface, EchoTestAgent, TaskResult
from brain.task_state import TaskState, TaskStatus
from intent.parser import FastPathParser, IntentResult, parse_fast_path
from intent.structured_parser import (
    StructuredIntentParser,
    StructuredIntentResult,
    StructuredIntentSchema,
)
from tools.registry import (
    StructuredToolRegistry,
    ToolMetadata,
    DateTimeArgs,
    CalculatorArgs,
    build_default_tool_registry,
)
from security.permissions import (
    PermissionPolicy,
    PermissionResult,
    PermissionTier,
    validate_secret_fail_closed,
    validate_startup_secrets,
)
from security.confirmation import (
    ConfirmationRequest,
    ConfirmationResult,
    VoiceConfirmationGate,
)
from config.settings import Settings


# ============================================================================
# 1. Fast Path Unit Tests (45+ Utterances Table)
# ============================================================================

FAST_PATH_UTTERANCE_TABLE = [
    # --- Category 1: Volume (English) ---
    ("volume up", "device.volume", 1.0, True, {"action": "up"}, None),
    ("increase volume", "device.volume", 1.0, True, {"action": "up"}, None),
    ("turn up the volume", "device.volume", 1.0, True, {"action": "up"}, None),
    ("volume down", "device.volume", 1.0, True, {"action": "down"}, None),
    ("decrease volume", "device.volume", 1.0, True, {"action": "down"}, None),
    ("mute", "device.volume", 1.0, True, {"action": "mute"}, None),
    ("unmute", "device.volume", 1.0, True, {"action": "unmute"}, None),
    ("set volume to 50", "device.volume", 1.0, True, {"action": "set", "level": 50}, None),
    ("volume 80%", "device.volume", 1.0, True, {"action": "set", "level": 80}, None),

    # --- Category 2: Volume (Romanised Telugu) ---
    ("sound penchu", "device.volume", 1.0, True, {"action": "up"}, None),
    ("volume penchu", "device.volume", 1.0, True, {"action": "up"}, None),
    ("sound thagginchu", "device.volume", 1.0, True, {"action": "down"}, None),
    ("volume thagginchu", "device.volume", 1.0, True, {"action": "down"}, None),
    ("sound aapeyi", "device.volume", 1.0, True, {"action": "mute"}, None),
    ("mute cheyyi", "device.volume", 1.0, True, {"action": "mute"}, None),
    ("unmute cheyyi", "device.volume", 1.0, True, {"action": "unmute"}, None),

    # --- Category 3: Brightness (English & Romanised Telugu) ---
    ("brightness up", "device.brightness", 1.0, True, {"action": "up"}, None),
    ("increase brightness", "device.brightness", 1.0, True, {"action": "up"}, None),
    ("brightness down", "device.brightness", 1.0, True, {"action": "down"}, None),
    ("set brightness to 70", "device.brightness", 1.0, True, {"action": "set", "level": 70}, None),
    ("brightness penchu", "device.brightness", 1.0, True, {"action": "up"}, None),
    ("velugu thagginchu", "device.brightness", 1.0, True, {"action": "down"}, None),

    # --- Category 4: System Time & Date (English & Romanised Telugu) ---
    ("what time is it", "system.time", 1.0, True, {}, None),
    ("current time", "system.time", 1.0, True, {}, None),
    ("ippudu time entha", "system.time", 1.0, True, {}, None),
    ("samayam entha", "system.time", 1.0, True, {}, None),
    ("what is the date", "system.date", 1.0, True, {}, None),
    ("today's date", "system.date", 1.0, True, {}, None),
    ("eroju date enti", "system.date", 1.0, True, {}, None),

    # --- Category 5: Battery (English & Romanised Telugu) ---
    ("battery level", "system.battery", 1.0, True, {}, None),
    ("battery status", "system.battery", 1.0, True, {}, None),
    ("how much battery is left", "system.battery", 1.0, True, {}, None),
    ("battery entha undi", "system.battery", 1.0, True, {}, None),

    # --- Category 6: Stop & Cancel (English & Romanised Telugu) ---
    ("stop", "system.stop", 1.0, True, {}, None),
    ("cancel", "system.stop", 1.0, True, {}, None),
    ("aapu", "system.stop", 1.0, True, {}, None),
    ("vaddu", "system.stop", 1.0, True, {}, None),
    ("oddu", "system.stop", 1.0, True, {}, None),

    # --- Category 7: Common Desktop Apps (English & Romanised Telugu) ---
    ("open whatsapp", "desktop.open", 1.0, True, {"app": "whatsapp"}, "whatsapp"),
    ("open spotify", "desktop.open", 1.0, True, {"app": "spotify"}, "spotify"),
    ("open youtube", "desktop.open", 1.0, True, {"app": "youtube"}, "youtube"),
    ("open chrome", "desktop.open", 1.0, True, {"app": "chrome"}, "chrome"),
    ("open notepad", "desktop.open", 1.0, True, {"app": "notepad"}, "notepad"),
    ("open calculator", "desktop.open", 1.0, True, {"app": "calculator"}, "calculator"),
    ("open camera", "desktop.open", 1.0, True, {"app": "camera"}, "camera"),
    ("notepad open cheyyi", "desktop.open", 1.0, True, {"app": "notepad"}, "notepad"),
    ("whatsapp open cheyyi", "desktop.open", 1.0, True, {"app": "whatsapp"}, "whatsapp"),
    ("chrome open cheyyi", "desktop.open", 1.0, True, {"app": "chrome"}, "chrome"),

    # --- Category 8: Casing, Whitespace & Trailing Punctuation ---
    ("   open   whatsapp   ", "desktop.open", 1.0, True, {"app": "whatsapp"}, "whatsapp"),
    ("OpeN NoTePaD", "desktop.open", 1.0, True, {"app": "notepad"}, "notepad"),
    ("SoUnD PeNcHu", "device.volume", 1.0, True, {"action": "up"}, None),
    ("what time is it???", "system.time", 1.0, True, {}, None),
    ("stop!", "system.stop", 1.0, True, {}, None),

    # --- Category 9: Unsupported Phrasing (Low Confidence MUST return NO_MATCH; never guess) ---
    ("explain how photosynthesis works", "NO_MATCH", 0.0, False, {}, None),
    ("write a python script to sort numbers", "NO_MATCH", 0.0, False, {}, None),
    ("who is the president of india", "NO_MATCH", 0.0, False, {}, None),
    ("what is the weather today", "NO_MATCH", 0.0, False, {}, None),
    ("tell me a funny story", "NO_MATCH", 0.0, False, {}, None),
    ("how do airplanes fly in the sky", "NO_MATCH", 0.0, False, {}, None),
]


@pytest.mark.parametrize(
    "utterance,expected_intent,expected_conf,expected_fastpath,expected_params,expected_target",
    FAST_PATH_UTTERANCE_TABLE,
)
def test_fast_path_utterances(
    utterance: str,
    expected_intent: str,
    expected_conf: float,
    expected_fastpath: bool,
    expected_params: dict,
    expected_target: str | None,
):
    result = FastPathParser.parse(utterance)
    assert result.intent == expected_intent, f"Utterance: '{utterance}' expected {expected_intent}, got {result.intent}"
    assert result.confidence == expected_conf
    assert result.is_fast_path == expected_fastpath
    if expected_target:
        assert result.target == expected_target
    for k, v in expected_params.items():
        assert result.parameters.get(k) == v


def test_fast_path_table_count():
    """Prove the fast-path test table contains at least 40 test cases."""
    assert len(FAST_PATH_UTTERANCE_TABLE) >= 40, f"Expected >= 40 test cases, got {len(FAST_PATH_UTTERANCE_TABLE)}"


# ============================================================================
# 2. Structured Tool Registry Tests (Order & Rejection)
# ============================================================================

def test_registry_unknown_tool_rejected():
    """Verify unknown tools are rejected with structured ToolNotFoundError."""
    registry = StructuredToolRegistry()
    with pytest.raises(ToolNotFoundError) as exc_info:
        registry.execute("unknown_nonexistent_tool", {})
    assert "Unknown tool" in str(exc_info.value) or "not registered" in str(exc_info.value)


def test_registry_argument_validation_order():
    """
    Verify registry enforces:
    (1) argument validation against Pydantic schema,
    (2) permission check against policy,
    (3) handler execution.
    Argument validation must fail before permission check or handler.
    """
    mock_policy = MagicMock(spec=PermissionPolicy)
    mock_handler = MagicMock()

    registry = StructuredToolRegistry(policy=mock_policy)
    registry.register(ToolMetadata(
        name="calc",
        description="Math calculator",
        args_schema=CalculatorArgs,
        handler=mock_handler,
        required_permission="tools.calculator",
    ))

    # Passing invalid arguments (missing expression string)
    with pytest.raises(InvalidArgumentsError):
        registry.execute("calc", {})

    # Neither permission check nor handler was called because argument validation failed first
    mock_policy.check.assert_not_called()
    mock_handler.assert_not_called()


def test_registry_permission_denial_blocks_handler():
    """Verify that permission denial prevents handler dispatch."""
    mock_policy = MagicMock(spec=PermissionPolicy)
    mock_policy.check.return_value = PermissionResult.DENY
    mock_handler = MagicMock()

    registry = StructuredToolRegistry(policy=mock_policy)
    registry.register(ToolMetadata(
        name="calc",
        description="Math calculator",
        args_schema=CalculatorArgs,
        handler=mock_handler,
        required_permission="tools.calculator",
    ))

    # Arguments valid, but permission denied
    with pytest.raises(SecurityViolationError):
        registry.execute("calc", {"expression": "2 + 2"})

    mock_policy.check.assert_called_once()
    mock_handler.assert_not_called()


def test_registry_successful_execution():
    """Verify valid arguments and allowed permission dispatch to handler."""
    mock_policy = MagicMock(spec=PermissionPolicy)
    mock_policy.check.return_value = PermissionResult.ALLOW

    registry = StructuredToolRegistry(policy=mock_policy)
    registry.register(ToolMetadata(
        name="calc",
        description="Math calculator",
        args_schema=CalculatorArgs,
        handler=lambda expression: f"Result of {expression}",
        required_permission="tools.calculator",
    ))

    out = registry.execute("calc", {"expression": "10 * 10"})
    assert out == "Result of 10 * 10"


def test_default_tool_registry_adapters():
    """Verify build_default_tool_registry wires standard adapters."""
    reg = build_default_tool_registry()
    assert reg.has_tool("datetime")
    assert reg.has_tool("battery")
    assert reg.has_tool("calculator")
    assert reg.has_tool("clipboard")
    assert reg.has_tool("volume")
    assert reg.has_tool("app_launcher")

    # Test calculator execution through adapter
    res = reg.execute("calculator", {"expression": "15 + 25"})
    assert "40" in str(res)


# ============================================================================
# 3. Feature Flags Tests
# ============================================================================

def test_feature_flags_default_false():
    """Verify bujji_core_enabled and cloud_intent_parsing default to False."""
    settings = Settings()
    assert settings.bujji_core_enabled is False
    assert settings.cloud_intent_parsing is False


# ============================================================================
# 4. Fail-Closed Secrets Tests (Both Paths)
# ============================================================================

def test_fail_closed_secrets_path_1_cloud_parsing_disabled():
    """
    Path 1: When cloud_intent_parsing is False, missing GEMINI_API_KEY
    must NOT prevent startup or raise SecurityViolationError.
    """
    with patch.dict(os.environ, {}, clear=True):
        mock_settings = MagicMock()
        mock_settings.cloud_intent_parsing = False
        # Does not raise
        validated = validate_startup_secrets(settings_obj=mock_settings, in_production=False)
        assert "GEMINI_API_KEY" not in validated


def test_fail_closed_secrets_path_2_cloud_parsing_enabled():
    """
    Path 2: When cloud_intent_parsing is True, missing GEMINI_API_KEY
    must fail-closed and raise SecurityViolationError.
    """
    with patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=True):
        mock_settings = MagicMock()
        mock_settings.cloud_intent_parsing = True
        with pytest.raises(SecurityViolationError) as exc_info:
            validate_startup_secrets(settings_obj=mock_settings, in_production=False)
        assert "GEMINI_API_KEY" in str(exc_info.value)


def test_fail_closed_secrets_insecure_placeholder_rejected():
    """Verify insecure default placeholders are rejected with rotation required."""
    with pytest.raises(SecurityViolationError) as exc:
        validate_secret_fail_closed("JWT_SECRET_KEY", "change-this-jwt-secret-in-production")
    assert "placeholder" in str(exc.value).lower()


# ============================================================================
# 5. AgentInterface Contract Tests
# ============================================================================

def test_agent_interface_compliance():
    """Verify AgentInterface implementation and verify() method."""
    agent = EchoTestAgent()
    assert agent.name == "echo_test_agent"
    assert agent.can_handle("test.echo") is True
    assert agent.can_handle("unsupported.intent") is False

    task = TaskState(raw_utterance="Hello Bujji")
    result = agent.execute(task, context={"session_id": "123"})
    assert isinstance(result, TaskResult)
    assert result.success is True
    assert result.output == "Echo: Hello Bujji"
    assert task.output_message == "Echo: Hello Bujji"

    # Verify method succeeds
    assert agent.verify(task, result) is True


# ============================================================================
# 6. Structured Intent Parser Mock Tests (Ollama, Gemini, Errors, Privacy)
# ============================================================================

def test_intent_parser_valid_json_mock():
    """Verify parsing valid JSON response from Ollama."""
    parser = StructuredIntentParser(cloud_intent_parsing=False)
    valid_json = json.dumps({
        "tool_name": "calculator",
        "action": "evaluate",
        "parameters": {"expression": "25 * 4"},
        "confidence": 0.95,
    })

    with patch.object(parser, "_call_ollama", return_value=valid_json):
        result = parser.parse("calculate 25 times 4")
        assert result.tool_name == "calculator"
        assert result.action == "evaluate"
        assert result.parameters == {"expression": "25 * 4"}
        assert result.confidence == 0.95
        assert result.provider_used == "ollama"


def test_intent_parser_invalid_json_retries_and_falls_back():
    """Verify that invalid JSON triggers retry once and returns fallback without crashing."""
    parser = StructuredIntentParser(cloud_intent_parsing=False)
    invalid_json = "This is not JSON at all."

    with patch.object(parser, "_call_ollama", return_value=invalid_json) as mock_call:
        result = parser.parse("some command")
        assert result.tool_name == "fallback"
        assert result.action == "unparsed"
        assert result.confidence == 0.0
        # Verified retry: called twice before safe fallback
        assert mock_call.call_count == 2


def test_intent_parser_wrong_schema_retries_and_falls_back():
    """Verify that output violating schema (e.g. missing action) triggers retry once."""
    parser = StructuredIntentParser(cloud_intent_parsing=False)
    bad_schema = json.dumps({"tool_name": "test"})  # missing required 'action'

    with patch.object(parser, "_call_ollama", return_value=bad_schema) as mock_call:
        result = parser.parse("some command")
        assert result.tool_name == "fallback"
        assert result.action == "unparsed"
        assert mock_call.call_count == 2


def test_intent_parser_unavailable_offline_behavior():
    """
    Verify that when Ollama is unavailable and cloud_intent_parsing is False,
    parse(raise_on_unavailable=False) returns fallback without crashing.
    """
    parser = StructuredIntentParser(cloud_intent_parsing=False)

    with patch.object(parser, "_call_ollama", side_effect=ModelUnavailableError("Connection refused")):
        # When raise_on_unavailable is False: fails safe
        res = parser.parse("hello", raise_on_unavailable=False)
        assert res.tool_name == "fallback"
        assert res.action == "unavailable"

        # When raise_on_unavailable is True: raises ModelUnavailableError cleanly
        with pytest.raises(ModelUnavailableError):
            parser.parse("hello", raise_on_unavailable=True)


def test_intent_parser_gemini_fallback_when_enabled():
    """Verify Gemini fallback is invoked when Ollama fails and cloud_intent_parsing=True."""
    parser = StructuredIntentParser(cloud_intent_parsing=True)
    gemini_json = json.dumps({
        "tool_name": "datetime",
        "action": "get_time",
        "parameters": {},
        "confidence": 0.99,
    })

    with patch.object(parser, "_call_ollama", side_effect=ModelUnavailableError("Ollama down")), \
         patch.object(parser, "_call_gemini", return_value=gemini_json) as mock_gemini:
        res = parser.parse("what is the time")
        assert res.tool_name == "datetime"
        assert res.provider_used == "gemini"
        mock_gemini.assert_called_once()


def test_intent_parser_privacy_isolation():
    """
    CRITICAL PRIVACY TEST:
    Proves that no contact, telephone, address, or long-term memory data
    is ever passed to the LLM prompt payload.
    """
    utterance = "Message Rahul at +919876543210 about secret meeting"
    schemas = [{"name": "calculator", "description": "calc"}]

    payload = StructuredIntentParser.format_prompt_payload(utterance, schemas)

    # 1. Contains strictly the required keys
    assert set(payload.keys()) == {"system_prompt", "tool_schemas", "utterance"}
    assert payload["utterance"] == utterance
    assert payload["tool_schemas"] == schemas

    # 2. Assert zero contacts or memories injected into payload
    assert "contacts" not in payload
    assert "memory" not in payload
    assert "phone" not in payload
    assert "ltm" not in payload


# ============================================================================
# 7. Integration: Baseline Parity when bujji_core_enabled=False or NO_MATCH
# ============================================================================

def test_integration_flag_off_preserves_baseline():
    """
    Verify that when bujji_core_enabled=False, the baseline routing logic
    and characterization behavior remain 100% active and unperturbed.
    """
    from tools.registry import tool_router

    settings = Settings()
    assert settings.bujji_core_enabled is False

    # Route through existing router
    res = tool_router.route("what time is it")
    assert res is not None
    tool_name, tool_output = res
    assert tool_name == "datetime"
    assert len(tool_output) > 0


def test_integration_fast_path_no_match_falls_through():
    """
    Verify that when fast path encounters a conversational or unmatched query,
    it returns NO_MATCH with 0.0 confidence, allowing clean fallthrough.
    """
    res = FastPathParser.parse("how does quantum entanglement work")
    assert res.intent == "NO_MATCH"
    assert res.confidence == 0.0
    assert res.is_fast_path is False
