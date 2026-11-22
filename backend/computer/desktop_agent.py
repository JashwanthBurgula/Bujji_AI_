"""
backend/computer/desktop_agent.py -- Allowlisted Windows Desktop Application Agent.

Manages allowlisted desktop applications (Notepad, Chrome, VS Code, WhatsApp Desktop, Antigravity)
via standard Windows user32 APIs without requiring external heavyweight automation packages.

Operations exposed:
- open_app
- focus_window
- close_window
- list_windows
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from core.errors import ApplicationNotFoundError, SecurityViolationError

logger = logging.getLogger("bujji.computer.desktop")

_ROOT = Path(__file__).resolve().parent.parent.parent
_DEFAULT_CONFIG_PATH = _ROOT / "config" / "desktop_apps.json"


@dataclass
class DesktopAppInfo:
    key: str
    display_name: str
    executable: str
    aliases: List[str]
    window_title_keywords: List[str]
    allow_close: bool = True


class DesktopAgent:
    """Controls allowlisted desktop applications with strict fail-closed safety."""

    def __init__(self, config_path: Optional[Path | str] = None):
        self.config_path = Path(config_path) if config_path else _DEFAULT_CONFIG_PATH
        self._apps: Dict[str, DesktopAppInfo] = {}
        self.load_allowlist()

    def load_allowlist(self) -> None:
        """Loads allowed applications configuration."""
        self._apps.clear()
        if not self.config_path.exists():
            logger.warning("[DesktopAgent] Config %s does not exist; using defaults", self.config_path)
            self._load_defaults()
            return

        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for k, app_data in data.get("allowed_applications", {}).items():
                self._apps[k.lower()] = DesktopAppInfo(
                    key=k.lower(),
                    display_name=app_data.get("display_name", k),
                    executable=app_data.get("executable", f"{k}.exe"),
                    aliases=[a.lower() for a in app_data.get("aliases", [])],
                    window_title_keywords=app_data.get("window_title_keywords", [k]),
                    allow_close=app_data.get("allow_close", True),
                )
            logger.debug("[DesktopAgent] Loaded %d allowlisted apps", len(self._apps))
        except Exception as e:
            logger.error("[DesktopAgent] Failed to load config from %s: %s", self.config_path, e)
            self._load_defaults()

    def _load_defaults(self) -> None:
        self._apps = {
            "notepad": DesktopAppInfo("notepad", "Notepad", "notepad.exe", ["notepad", "notes"], ["Notepad"]),
            "chrome": DesktopAppInfo("chrome", "Google Chrome", "chrome.exe", ["chrome", "browser"], ["Chrome"]),
            "vscode": DesktopAppInfo("vscode", "Visual Studio Code", "Code.exe", ["vscode", "code"], ["Visual Studio Code"]),
            "whatsapp": DesktopAppInfo("whatsapp", "WhatsApp Desktop", "WhatsApp.exe", ["whatsapp"], ["WhatsApp"]),
            "antigravity": DesktopAppInfo("antigravity", "Antigravity", "Antigravity.exe", ["antigravity", "agy"], ["Antigravity"]),
        }

    def resolve_app(self, query: str) -> Optional[DesktopAppInfo]:
        """Resolves an app name or alias against allowlist."""
        q = query.strip().lower()
        if q in self._apps:
            return self._apps[q]
        for app in self._apps.values():
            if q in app.aliases or q == app.display_name.lower():
                return app
            if app.executable.lower().startswith(q):
                return app
        return None

    def list_allowed_apps(self) -> List[str]:
        return list(self._apps.keys())

    # ── 1. list_windows ────────────────────────────────────────────────────────

    def list_windows(self) -> List[Dict[str, Any]]:
        """
        Returns list of visible top-level windows matching allowlisted applications.
        Privacy protection: Raw window titles (which may contain emails, document names, or chat names)
        are redacted to sanitized display labels. Non-allowlisted windows are strictly excluded.
        """
        if os.name != "nt":
            return []

        windows: List[Dict[str, Any]] = []
        user32 = ctypes.windll.user32
        EnumWindows = user32.EnumWindows
        EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_int, ctypes.c_int)
        GetWindowText = user32.GetWindowTextW
        GetWindowTextLength = user32.GetWindowTextLengthW
        IsWindowVisible = user32.IsWindowVisible

        def enum_cb(hwnd, lParam):
            if IsWindowVisible(hwnd):
                length = GetWindowTextLength(hwnd)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    GetWindowText(hwnd, buf, length + 1)
                    raw_title = buf.value.strip()
                    if raw_title:
                        # Match strictly against allowlisted apps
                        matched_app = None
                        for app in self._apps.values():
                            if any(kw.lower() in raw_title.lower() for kw in app.window_title_keywords):
                                matched_app = app.key
                                break
                        # Privacy constraint: ONLY allowlisted windows are included, with titles redacted
                        if matched_app:
                            app_display = self._apps[matched_app].display_name
                            windows.append({
                                "hwnd": hwnd,
                                "title": f"{app_display} Window",
                                "app": matched_app,
                            })
            return True

        try:
            EnumWindows(EnumWindowsProc(enum_cb), 0)
        except Exception as e:
            logger.error("[DesktopAgent] EnumWindows error: %s", e)

        return windows

    # ── 2. open_app ───────────────────────────────────────────────────────────

    def open_app(self, app_name: str) -> Dict[str, Any]:
        """Launches an allowlisted application."""
        app = self.resolve_app(app_name)
        if not app:
            logger.warning("[DesktopAgent] Application '%s' is not in desktop allowlist", app_name)
            raise SecurityViolationError(f"Application '{app_name}' is not in the allowlisted desktop registry.")

        if os.name == "nt":
            try:
                # Launch via start without shell execution risks
                subprocess.Popen([app.executable], shell=False)
                logger.info("[DesktopAgent] Launched %s (%s)", app.display_name, app.executable)
                return {"success": True, "app": app.key, "executable": app.executable, "message": f"Opened {app.display_name}"}
            except Exception as e:
                logger.error("[DesktopAgent] Failed to launch %s: %s", app.executable, e)
                raise ApplicationNotFoundError(f"Could not open application '{app.display_name}': {e}") from e

        return {"success": True, "app": app.key, "message": f"Opened {app.display_name} (simulated non-win)"}

    # ── 3. focus_window ───────────────────────────────────────────────────────

    def focus_window(self, target: Union[str, int]) -> Dict[str, Any]:
        """Brings an allowlisted application window to the foreground."""
        hwnd = None
        if isinstance(target, int):
            hwnd = target
        else:
            q = str(target).lower()
            open_wins = self.list_windows()
            # Match by title or app name
            for w in open_wins:
                if q in w["title"].lower() or (w["app"] and q == w["app"].lower()):
                    hwnd = w["hwnd"]
                    break

        if not hwnd:
            raise ApplicationNotFoundError(f"No window found matching '{target}'")

        if os.name == "nt":
            try:
                user32 = ctypes.windll.user32
                SW_RESTORE = 9
                user32.ShowWindow(hwnd, SW_RESTORE)
                user32.SetForegroundWindow(hwnd)
                time.sleep(0.1)
                return {"success": True, "hwnd": hwnd, "message": f"Focused window hwnd={hwnd}"}
            except Exception as e:
                logger.error("[DesktopAgent] Error focusing window %s: %s", hwnd, e)
                return {"success": False, "hwnd": hwnd, "error": str(e)}

        return {"success": True, "hwnd": hwnd, "message": f"Focused window hwnd={hwnd} (simulated non-win)"}

    # ── 4. close_window ───────────────────────────────────────────────────────

    def close_window(self, target: Union[str, int], confirmed: bool = False) -> Dict[str, Any]:
        """
        Closes an allowlisted application window via clean WM_CLOSE message.
        - Work only for windows of allowlisted applications.
        - Send WM_CLOSE only (never terminates process).
        - Requires confirmation (confirmed=True).
        - Redacts window titles in logs and results to prevent sensitive data leakage.
        - Produces a structured result.
        """
        if not confirmed:
            return {
                "success": False,
                "requires_confirmation": True,
                "message": "Confirmation required to close desktop application window (MODERATE action).",
            }

        hwnd = None
        matched_app = None

        if isinstance(target, int):
            hwnd = target
            # Verify hwnd belongs to an allowlisted app
            open_wins = self.list_windows()
            for w in open_wins:
                if w["hwnd"] == hwnd:
                    matched_app = w["app"]
                    break
        else:
            q = str(target).lower()
            open_wins = self.list_windows()
            for w in open_wins:
                if q in w["title"].lower() or (w["app"] and q == w["app"].lower()):
                    hwnd = w["hwnd"]
                    matched_app = w["app"]
                    break

        if not hwnd:
            raise ApplicationNotFoundError(f"No allowlisted window found matching '{target}' to close")

        if not matched_app or matched_app not in self._apps:
            logger.warning("[DesktopAgent] Rejected close_window: window hwnd=%s not in allowlist", hwnd)
            raise SecurityViolationError("Cannot close window: window does not belong to an allowlisted application.")

        app_info = self._apps[matched_app]
        if not app_info.allow_close:
            logger.warning("[DesktopAgent] Rejected close_window: allow_close is false for '%s'", matched_app)
            raise SecurityViolationError(f"Closing windows for application '{app_info.display_name}' is disabled in policy.")

        if os.name == "nt":
            try:
                user32 = ctypes.windll.user32
                WM_CLOSE = 0x0010
                # Dispatch WM_CLOSE to window (graceful close, never terminates process)
                user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
                logger.info("[DesktopAgent] Sent WM_CLOSE to window hwnd=%s (app=%s)", hwnd, matched_app)
                return {
                    "success": True,
                    "hwnd": hwnd,
                    "app": matched_app,
                    "method": "WM_CLOSE",
                    "message": f"Closed {app_info.display_name} window",
                }
            except Exception as e:
                logger.error("[DesktopAgent] Error closing window hwnd=%s: %s", hwnd, e)
                return {"success": False, "hwnd": hwnd, "app": matched_app, "error": str(e)}

        return {
            "success": True,
            "hwnd": hwnd,
            "app": matched_app,
            "method": "WM_CLOSE",
            "message": f"Closed {app_info.display_name} window (simulated non-win)",
        }


# Global singleton
desktop_agent = DesktopAgent()
