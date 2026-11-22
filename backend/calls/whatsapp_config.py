"""
calls/whatsapp_config.py -- Central configuration for WhatsApp UI-specific identifiers.

All WhatsApp UI strings, accessible names, markers, timeouts, and geometry thresholds
are maintained here. When WhatsApp Desktop updates its UI, only this file needs changes.
"""
from __future__ import annotations

import re
from typing import Optional

# ── WhatsApp UI Button Names (from Phase 0 verified dump) ─────────────────────
VOICE_CALL_BUTTON_NAME: str = "Voice call"
VIDEO_CALL_BUTTON_NAME: str = "Video call"

# Blacklisted buttons that must NEVER be invoked for an in-chat call
BLACKLISTED_BUTTON_NAMES: list[str] = [
    "Calls",           # Left sidebar Calls navigation tab
    "Chats",           # Left sidebar Chats navigation tab
    "Status",          # Left sidebar Status navigation tab
    "Channels",        # Left sidebar Channels tab
    "Communities",     # Left sidebar Communities tab
    "Locked chats",    # Left sidebar Locked chats tab
    "Meta AI",         # Left sidebar Meta AI tab
    "Media",           # Left sidebar Media tab
    "You",             # Left sidebar Profile tab
]

# Contact search box inside WhatsApp Desktop
CONTACT_SEARCH_BOX_NAME: str = "Search or start a new chat"
CONTACT_SEARCH_BOX_AID: str = "_r_e_"

# Window class and title
WHATSAPP_WINDOW_TITLE: str = "WhatsApp"
WHATSAPP_WINDOW_CLASS: str = "WinUIDesktopWin32WindowClass"
WHATSAPP_PROCESS_NAME: str = "WhatsApp.Root.exe"

# ── Geometry Thresholds (pixels) ─────────────────────────────────────────────
# Elements with X < SIDEBAR_MAX_WIDTH are part of the left navigation/sidebar
SIDEBAR_MAX_WIDTH: int = 340

# Elements with Y < HEADER_MAX_HEIGHT are part of the chat header bar
HEADER_MAX_HEIGHT: int = 180

# ── Verifier Markers ─────────────────────────────────────────────────────────
# Text or button labels indicating an active or ringing call screen
CALL_SCREEN_ACTIVE_MARKERS: list[str] = [
    "Calling",
    "Ringing",
    "End call",
    "Leave call",
    "Mute",
    "Turn off microphone",
    "Turn camera off",
    "Camera off",
    "Microphone off",
    "Connected",
]

# Confirmation dialog markers (e.g. "Start call?" prompt)
CALL_CONFIRM_DIALOG_MARKERS: list[str] = [
    "Start call",
    "Call",
    "Yes",
    "Start",
]

# ── Inbound Remote Calling Markers ───────────────────────────────────────────
INCOMING_CALL_MARKERS: list[str] = [
    "Incoming voice call",
    "Incoming video call",
    "Incoming call",
    "Incoming WhatsApp call",
]

ACCEPT_CALL_BUTTON_NAMES: list[str] = [
    "Accept",
    "Answer",
    "Accept call",
    "Accept with audio",
    "Accept with video",
    "Join",
]

DECLINE_CALL_BUTTON_NAMES: list[str] = [
    "Decline",
    "Reject",
    "Dismiss",
    "Ignore",
    "Decline call",
    "Decline\xa0call",
    "Leave call",
    "End call",
]

# ── Timeouts & Timing (seconds) ──────────────────────────────────────────────
WHATSAPP_LAUNCH_TIMEOUT: float = 15.0
CHAT_READY_TIMEOUT: float = 15.0
BUTTON_SEARCH_TIMEOUT: float = 6.0
CALL_SCREEN_TIMEOUT: float = 15.0
POLL_INTERVAL: float = 0.4

# ── Behavioral Flags ─────────────────────────────────────────────────────────
# When True, Bujji will ask for voice confirmation before placing the call.
# Skippable for exact matches via this config flag.
CONFIRM_BEFORE_CALL: bool = False


def is_dummy_phone_number(phone: Optional[str]) -> bool:
    """
    Returns True if the phone number is None, empty, has fewer than 10 digits,
    or matches dummy placeholder sequences (e.g. 9876543210..9876543219, 1234567890, 0000000000).
    """
    if not phone:
        return True
    digits = re.sub(r"[^\d]", "", str(phone))
    if len(digits) < 10:
        return True
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    if digits in [f"987654321{i}" for i in range(10)]:
        return True
    if digits in ("1234567890", "0000000000", "1111111111", "9999999999", "8888888888"):
        return True
    return False


def get_top_right_safe_zone(win_rect: Any) -> tuple[int, int, int, int]:
    """
    Rule C: Safe Search Zone calculation.
    Computes (x, y, width, height) of the top-right header safe zone for call controls.
    Restricts search to X: 70% to 100% of window width, Y: 0% to 15% of window height.
    """
    if hasattr(win_rect, "left"):
        left, top, right, bottom = win_rect.left, win_rect.top, win_rect.right, win_rect.bottom
    elif isinstance(win_rect, (tuple, list)) and len(win_rect) == 4:
        left, top, right, bottom = win_rect
    elif isinstance(win_rect, dict):
        left, top = win_rect.get("left", 0), win_rect.get("top", 0)
        right = win_rect.get("right", left + win_rect.get("width", 0))
        bottom = win_rect.get("bottom", top + win_rect.get("height", 0))
    else:
        left, top, right, bottom = 0, 0, 1920, 1080

    w = max(0, right - left)
    h = max(0, bottom - top)

    safe_x = max(0, int(left + w * 0.70))
    safe_y = max(0, int(top))
    safe_w = int(w * 0.30)
    safe_h = min(HEADER_MAX_HEIGHT, max(120, int(h * 0.15)))
    return (safe_x, safe_y, safe_w, safe_h)


