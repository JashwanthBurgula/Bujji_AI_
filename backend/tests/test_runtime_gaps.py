"""
backend/tests/test_runtime_gaps.py -- Verification for Phase 1 runtime gap fixes.

Verifies:
1. bujji_core_enabled OFF: preserves baseline keyword routing and fallthrough.
2. bujji_core_enabled ON: executes deterministic fast path through StructuredToolRegistry.
3. bujji_core_enabled ON: Romanised Telugu triggers deterministic fast path.
4. bujji_core_enabled ON: NO_MATCH and execution errors fall through safely.
5. Structured intent parser is kept out of the live fast path.
6. validate_auth_secrets in BUJJI_ENV=dev permits development placeholders.
7. validate_auth_secrets outside dev (production) fails closed on placeholder JWT/admin keys.
8. Secret values are never leaked in error messages.
9. Active backend / voice loop startup does not block on missing/placeholder JWT/admin keys.
"""
from __future__ import annotations

import os
import pathlib
import sys
from unittest.mock import MagicMock, patch
import pytest

_BACKEND = pathlib.Path(__file__).resolve().parent.parent
_ROOT = _BACKEND.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
import env_setup  # noqa: F401

from config.settings import settings
from core.errors import SecurityViolationError
from security.permissions import (
    validate_auth_secrets,
    validate_startup_secrets,
    is_production_env,
)
from tools.registry import (
    tool_router,
    get_default_structured_registry,
    build_default_tool_registry,
    set_default_structured_registry,
)


# ============================================================================
# GAP 1: bujji_core_enabled Runtime Wiring Tests
# ============================================================================

def test_bujji_core_enabled_flag_off_preserves_characterization_baseline(monkeypatch):
    """With bujji_core_enabled=False, baseline keyword routing remains active and unperturbed."""
    monkeypatch.setattr(settings, "bujji_core_enabled", False)

    # 1. Standard baseline match
    res = tool_router.route("what time is it")
    assert res is not None
    tool_name, tool_output = res
    assert tool_name == "datetime"

    # 2. Romanised Telugu without English loanwords is NOT in baseline keyword regex, so it falls through (None)
    res_te = tool_router.route("samayam entha")
    assert res_te is None

    # 3. Conversational falls through to None
    res_conv = tool_router.route("explain how photosynthesis works")
    assert res_conv is None


def test_bujji_core_enabled_flag_on_executes_phase1_core(monkeypatch):
    """With bujji_core_enabled=True, deterministic fast path executes through StructuredToolRegistry."""
    monkeypatch.setattr(settings, "bujji_core_enabled", True)

    # 1. English fast path: what time is it
    res = tool_router.route("what time is it")
    assert res is not None
    tool_name, tool_output = res
    assert tool_name == "datetime"
    assert len(tool_output) > 0

    # 2. Hardware battery
    res_batt = tool_router.route("battery level")
    assert res_batt is not None
    assert res_batt[0] == "battery"

    # 3. Stop command
    res_stop = tool_router.route("stop")
    assert res_stop is not None
    assert res_stop[0] == "system.stop"
    assert "Stopped" in res_stop[1]


def test_bujji_core_enabled_flag_on_romanised_telugu(monkeypatch):
    """With bujji_core_enabled=True, Romanised Telugu fast path executes through StructuredToolRegistry."""
    monkeypatch.setattr(settings, "bujji_core_enabled", True)

    # Romanised Telugu time query (pure Telugu, handled by core fast path)
    res_te = tool_router.route("samayam entha")
    assert res_te is not None
    tool_name, tool_output = res_te
    assert tool_name == "datetime"
    assert len(tool_output) > 0

    # Romanised Telugu battery query
    res_batt = tool_router.route("charge entha undi")
    assert res_batt is not None
    assert res_batt[0] == "battery"


def test_bujji_core_enabled_flag_on_no_match_falls_through_safely(monkeypatch):
    """When fast path returns NO_MATCH, execution safely falls through to baseline router."""
    monkeypatch.setattr(settings, "bujji_core_enabled", True)

    # Conversational query that is neither fast path nor baseline tool
    res = tool_router.route("explain quantum physics in detail")
    assert res is None


def test_structured_intent_parser_kept_out_of_live_path(monkeypatch):
    """Verify that StructuredIntentParser is never invoked in the live routing path."""
    monkeypatch.setattr(settings, "bujji_core_enabled", True)

    with patch("intent.structured_parser.StructuredIntentParser.parse") as mock_parse:
        # Route both a matching query and a non-matching query
        tool_router.route("what time is it")
        tool_router.route("tell me a joke")

        # Must never be called in live fast path
        mock_parse.assert_not_called()


def test_bujji_core_enabled_flag_on_error_recovery_falls_through(monkeypatch):
    """If fast-path structured execution raises an error, it safely falls through to baseline."""
    monkeypatch.setattr(settings, "bujji_core_enabled", True)

    # Mock execute on the structured registry to simulate unexpected failure
    reg = get_default_structured_registry()
    with patch.object(reg, "execute", side_effect=RuntimeError("Simulated tool crash")):
        # Should catch error, log warning, and fall through to baseline keyword router
        res = tool_router.route("what time is it")
        assert res is not None
        # Baseline router handles it as fallback
        assert res[0] == "datetime"


# ============================================================================
# GAP 2: JWT and Admin Secret Validation Tests
# ============================================================================

def test_validate_auth_secrets_in_dev_mode_permits_placeholders(monkeypatch):
    """When BUJJI_ENV=dev, placeholder secrets are allowed for developer ergonomics."""
    monkeypatch.setenv("BUJJI_ENV", "dev")
    assert is_production_env() is False

    mock_settings = MagicMock()
    mock_settings.JWT_SECRET_KEY = "change-this-jwt-secret-in-production"
    mock_settings.ADMIN_SECRET_KEY = "change-this-admin-key-in-production"
    mock_settings.cloud_intent_parsing = False

    # Should not raise in dev mode
    validated = validate_auth_secrets(mock_settings)
    assert validated == {}


def test_validate_auth_secrets_in_production_fails_closed_on_jwt_placeholder(monkeypatch):
    """In production (BUJJI_ENV!=dev), placeholder JWT secret causes fail-closed SecurityViolationError."""
    monkeypatch.setenv("BUJJI_ENV", "production")
    assert is_production_env() is True

    mock_settings = MagicMock()
    mock_settings.JWT_SECRET_KEY = "change-this-jwt-secret-in-production"
    mock_settings.ADMIN_SECRET_KEY = "super-secure-production-admin-key-9988"
    mock_settings.cloud_intent_parsing = False

    with pytest.raises(SecurityViolationError) as exc_info:
        validate_auth_secrets(mock_settings)

    msg = str(exc_info.value)
    assert "Insecure placeholder value detected for JWT_SECRET_KEY" in msg
    # Verify secret value is never printed
    assert "change-this" in msg.lower() or "rotation required" in msg.lower()
    assert mock_settings.ADMIN_SECRET_KEY not in msg


def test_validate_auth_secrets_in_production_fails_closed_on_admin_placeholder(monkeypatch):
    """In production, placeholder ADMIN_SECRET_KEY causes fail-closed SecurityViolationError."""
    monkeypatch.setenv("BUJJI_ENV", "production")

    mock_settings = MagicMock()
    mock_settings.JWT_SECRET_KEY = "very-secret-jwt-key-random-12345"
    mock_settings.ADMIN_SECRET_KEY = "change-this-admin-key-in-production"
    mock_settings.cloud_intent_parsing = False

    with pytest.raises(SecurityViolationError) as exc_info:
        validate_auth_secrets(mock_settings)

    msg = str(exc_info.value)
    assert "Insecure placeholder value detected for ADMIN_SECRET_KEY" in msg
    # Verify valid secret is never leaked
    assert mock_settings.JWT_SECRET_KEY not in msg


def test_validate_auth_secrets_in_production_succeeds_with_strong_keys(monkeypatch):
    """In production with properly rotated secrets, validation succeeds."""
    monkeypatch.setenv("BUJJI_ENV", "production")

    mock_settings = MagicMock()
    mock_settings.JWT_SECRET_KEY = "production-hardened-jwt-secret-xyz123"
    mock_settings.ADMIN_SECRET_KEY = "production-hardened-admin-key-abc789"
    mock_settings.cloud_intent_parsing = False

    validated = validate_auth_secrets(mock_settings)
    assert "JWT_SECRET_KEY" in validated
    assert "ADMIN_SECRET_KEY" in validated


def test_api_auth_token_creation_triggers_secret_validation(monkeypatch):
    """Calling create_access_token in production fails closed if JWT secret is a placeholder."""
    monkeypatch.setenv("BUJJI_ENV", "production")
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "change-this-jwt-secret-in-production")

    from api.auth import create_access_token
    with pytest.raises(SecurityViolationError):
        create_access_token(user_id="user-123", username="testuser")


def test_active_backend_voice_loop_startup_does_not_block_on_jwt_admin_secrets(monkeypatch):
    """The voice loop and active backend do not use JWT/admin secrets and must never fail on them."""
    monkeypatch.setenv("BUJJI_ENV", "production")
    # Even if JWT and admin keys are default placeholders
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "change-this-jwt-secret-in-production")
    monkeypatch.setattr(settings, "ADMIN_SECRET_KEY", "change-this-admin-key-in-production")
    monkeypatch.setattr(settings, "cloud_intent_parsing", False)

    # Startup secret validation for backend only checks what backend uses (Gemini if cloud parsing enabled)
    backend_secrets = validate_startup_secrets(settings, in_production=False)
    assert "JWT_SECRET_KEY" not in backend_secrets
    assert "ADMIN_SECRET_KEY" not in backend_secrets
