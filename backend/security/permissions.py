"""
backend/security/permissions.py -- Permission Policy Engine.

Evaluates requested tool actions against declarative risk tiers (SAFE, MODERATE, HIGH_IMPACT)
and enforces fail-closed authorization rules.
"""
from __future__ import annotations

import json
import logging
import os
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Optional, Set

logger = logging.getLogger(__name__)


class PermissionTier(str, Enum):
    SAFE = "SAFE"
    MODERATE = "MODERATE"
    HIGH_IMPACT = "HIGH_IMPACT"


class PermissionResult(str, Enum):
    ALLOW = "ALLOW"
    CONFIRM = "CONFIRM"
    DENY = "DENY"


class PermissionPolicy:
    """Evaluates whether an action is allowed, requires confirmation, or is denied."""

    def __init__(self, config_path: Optional[Path | str] = None) -> None:
        if config_path is None:
            # Default to config/permissions.json from repo root or backend parent
            try:
                from paths import PROJECT_ROOT
                self.config_path = Path(PROJECT_ROOT) / "config" / "permissions.json"
            except ImportError:
                self.config_path = Path(__file__).resolve().parent.parent.parent / "config" / "permissions.json"
        else:
            self.config_path = Path(config_path)

        self._safe_actions: Set[str] = set()
        self._moderate_actions: Set[str] = set()
        self._high_impact_actions: Set[str] = set()
        self.load_policy()

    def load_policy(self) -> None:
        if not self.config_path.exists():
            logger.warning("Permission policy config not found at %s; using hardcoded fallback", self.config_path)
            self._load_defaults()
            return

        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            tiers = data.get("tiers", {})
            self._safe_actions = set(tiers.get("SAFE", []))
            self._moderate_actions = set(tiers.get("MODERATE", []))
            self._high_impact_actions = set(tiers.get("HIGH_IMPACT", []))
            logger.debug("Loaded %d SAFE, %d MODERATE, %d HIGH_IMPACT actions from %s",
                         len(self._safe_actions), len(self._moderate_actions), len(self._high_impact_actions), self.config_path)
        except Exception as e:
            logger.error("Failed to load permission policy from %s: %s; falling back to defaults", self.config_path, e)
            self._load_defaults()

    def _load_defaults(self) -> None:
        self._safe_actions = {
            "launch_app", "get_time", "get_battery", "calculate", "set_timer",
            "set_alarm", "lock_screen", "read_clipboard", "take_screenshot",
            "get_system_info", "play_music", "pause_music", "next_track", "adjust_volume",
            "tools.datetime", "tools.battery", "tools.calculator", "tools.clipboard",
            "device.volume", "device.brightness", "desktop.open", "system.stop",
            "browser.open_url", "tools.browser_open_url", "browser_open_url",
            "browser.screenshot", "tools.browser_screenshot", "browser_screenshot",
            "browser.read_page", "tools.browser_read_page", "browser_read_page",
            "browser.find", "tools.browser_find", "browser_find",
            "browser.wait_for", "tools.browser_wait_for", "browser_wait_for",
            "browser.current_url", "tools.browser_current_url", "browser_current_url",
            "browser.title", "tools.browser_title", "browser_title",
            "desktop.open_app", "tools.desktop_open_app", "desktop_open_app",
            "desktop.focus_window", "tools.desktop_focus_window", "desktop_focus_window",
            "desktop.list_windows", "tools.desktop_list_windows", "desktop_list_windows",
        }
        self._moderate_actions = {
            "whatsapp_send_message", "initiate_call", "type_chat_prompt",
            "type_ide_prompt", "run_project_command", "navigate_url",
            "browser.type_text", "tools.browser_type_text", "browser_type_text",
            "browser.click", "tools.browser_click", "browser_click",
            "browser.press_key", "tools.browser_press_key", "browser_press_key",
            "browser.scroll", "tools.browser_scroll", "browser_scroll",
            "browser.upload", "tools.browser_upload", "browser_upload",
            "desktop.close_window", "tools.desktop_close_window", "desktop_close_window",
        }
        self._high_impact_actions = {
            "submit_ide_prompt", "submit_chat_prompt", "delete_file",
            "git_reset", "clear_memory_store", "execute_shell_script"
        }

    def get_tier(self, action: str, context: Optional[Dict[str, Any]] = None) -> Optional[PermissionTier]:
        """
        Determines the permission tier for an action, applying context elevation rules.
        For example: typing into an IDE without submit is MODERATE, but submitting is HIGH_IMPACT.
        """
        ctx = context or {}

        # Context elevation: if submitting in IDE or chat, elevate to HIGH_IMPACT
        if action in ("type_ide_prompt", "type_chat_prompt") and ctx.get("submit") is True:
            return PermissionTier.HIGH_IMPACT

        if action in self._safe_actions:
            return PermissionTier.SAFE
        elif action in self._moderate_actions:
            return PermissionTier.MODERATE
        elif action in self._high_impact_actions:
            return PermissionTier.HIGH_IMPACT

        # Unknown action -> not in any tier
        return None

    def check(self, action: str, context: Optional[Dict[str, Any]] = None) -> PermissionResult:
        """
        Evaluates the action:
        - SAFE -> ALLOW (auto-executes)
        - MODERATE -> CONFIRM (requires voice confirmation)
        - HIGH_IMPACT -> CONFIRM (requires strict voice confirmation)
        - Unknown -> DENY (fail-closed, blocks execution)
        """
        tier = self.get_tier(action, context)

        if tier == PermissionTier.SAFE:
            return PermissionResult.ALLOW
        elif tier in (PermissionTier.MODERATE, PermissionTier.HIGH_IMPACT):
            return PermissionResult.CONFIRM
        else:
            logger.warning("Security Policy: Denied unknown action '%s'", action)
            return PermissionResult.DENY


INSECURE_PLACEHOLDER_SECRETS = {
    "change-this-jwt-secret-in-production",
    "change-this-admin-key-in-production",
    "your-secret-key-here",
    "default_jwt_secret",
    "default_admin_secret",
}


def validate_secret_fail_closed(secret_name: str, secret_value: Optional[str]) -> str:
    """
    Validates that a secret is neither empty nor a known insecure default placeholder.
    Fails closed by raising SecurityViolationError if invalid.
    """
    from core.errors import SecurityViolationError

    if not secret_value or not secret_value.strip():
        raise SecurityViolationError(f"Missing required secret: {secret_name}")

    val = secret_value.strip()
    if val in INSECURE_PLACEHOLDER_SECRETS or "change-this" in val.lower():
        raise SecurityViolationError(f"Insecure placeholder value detected for {secret_name}. Rotation required.")

    return val


def is_production_env() -> bool:
    """Check if environment is production (i.e. not dev/development)."""
    env = os.environ.get("BUJJI_ENV", "").strip().lower()
    return env not in ("dev", "development")


def validate_auth_secrets(settings_obj: Any = None) -> Dict[str, str]:
    """
    Validate JWT and Admin secrets specifically for legacy auth and server paths.
    Honors BUJJI_ENV=dev rule:
    - In dev mode (BUJJI_ENV=dev), allows development defaults and logs notice.
    - In production, enforces fail-closed rotation of placeholder secrets.
    Never prints secret values.
    """
    if not is_production_env():
        logger.info("[AUTH] BUJJI_ENV=dev active: skipping strict secret validation")
        return {}

    return validate_startup_secrets(settings_obj=settings_obj, in_production=True)


def validate_startup_secrets(settings_obj: Any = None, in_production: bool = False) -> Dict[str, str]:
    """
    Validate required secrets at startup ONLY for the features actually being used.
    - If cloud_intent_parsing is false, missing GEMINI_API_KEY must NOT prevent system startup.
    - If cloud_intent_parsing is true, GEMINI_API_KEY must be present and valid.
    - In production, JWT_SECRET_KEY and ADMIN_SECRET_KEY must be non-placeholder.
    """
    validated: Dict[str, str] = {}
    if settings_obj is None:
        try:
            from config.settings import settings as app_settings
            settings_obj = app_settings
        except Exception:
            settings_obj = None

    cloud_parsing = getattr(settings_obj, "cloud_intent_parsing", False) if settings_obj else False
    if cloud_parsing:
        gemini_key = os.environ.get("GEMINI_API_KEY", "")
        validated["GEMINI_API_KEY"] = validate_secret_fail_closed("GEMINI_API_KEY", gemini_key)

    if in_production and settings_obj:
        jwt_key = getattr(settings_obj, "JWT_SECRET_KEY", "") or os.environ.get("JWT_SECRET_KEY", "")
        admin_key = getattr(settings_obj, "ADMIN_SECRET_KEY", "") or os.environ.get("ADMIN_SECRET_KEY", "")
        validated["JWT_SECRET_KEY"] = validate_secret_fail_closed("JWT_SECRET_KEY", jwt_key)
        validated["ADMIN_SECRET_KEY"] = validate_secret_fail_closed("ADMIN_SECRET_KEY", admin_key)

    return validated
