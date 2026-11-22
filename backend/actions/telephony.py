"""
actions/telephony.py — Phone call assistance (best-effort, local, free).

Windows limitations:
  Full auto-answer like Siri requires mobile OS integration (TelecomManager on
  Android, CallKit on iOS). On Windows we support:
    - Open Phone Link / Your Phone for manual call handling
    - Decline via media/phone shortcuts where Phone Link is active
    - TTS message preparation for "speak on my behalf" (reads script aloud)

When Bujji mobile client ships (Phase 6), this module gets a platform adapter.
"""
from __future__ import annotations

import logging
import platform
import subprocess
from typing import Optional

from actions.app_launcher import launch_app
from actions.models import ActionResult, ActionType

logger = logging.getLogger("bujji.actions.telephony")


def open_phone_link() -> ActionResult:
    """Open Microsoft Phone Link for call management."""
    return launch_app("phone link")


def answer_call() -> ActionResult:
    """
    Best-effort call answer on Windows.
    Opens Phone Link and sends Accept shortcut if the app is running.
    """
    if platform.system() != "Windows":
        return ActionResult(
            success=True, action=ActionType.ANSWER_CALL,
            message="[mock] Answering the call.",
        )

    # Open Phone Link first
    launch_app("phone link")

    try:
        # Phone Link often responds to Ctrl+Shift+A for answer when focused
        # We use PowerShell SendKeys to the Phone Link window
        ps = """
        Add-Type @"
        using System;
        using System.Runtime.InteropServices;
        public class Win32 {
            [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
        }
"@
        $proc = Get-Process -Name 'PhoneExperienceHost','YourPhoneApp' -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($proc) {
            [Win32]::SetForegroundWindow($proc.MainWindowHandle) | Out-Null
            Start-Sleep -Milliseconds 300
            Add-Type -AssemblyName System.Windows.Forms
            [System.Windows.Forms.SendKeys]::SendWait('^{+}A')
            'focused'
        } else {
            'no_process'
        }
        """
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, timeout=8,
        )
        out = (r.stdout or "").strip()
        if out == "focused":
            return ActionResult(
                success=True, action=ActionType.ANSWER_CALL,
                message="Answering the call via Phone Link.",
            )
        return ActionResult(
            success=True, action=ActionType.ANSWER_CALL,
            message=(
                "I opened Phone Link. Tap Accept on the call, or connect your phone "
                "for full hands-free call answering with the Bujji mobile app."
            ),
        )
    except Exception as e:
        logger.warning("answer_call: %s", e)
        return ActionResult(
            success=True, action=ActionType.ANSWER_CALL,
            message="I opened Phone Link. Please accept the call there.",
        )


def decline_call() -> ActionResult:
    """Decline incoming call via Phone Link shortcut."""
    if platform.system() != "Windows":
        return ActionResult(
            success=True, action=ActionType.DECLINE_CALL,
            message="[mock] Declining the call.",
        )
    try:
        ps = """
        Add-Type -AssemblyName System.Windows.Forms
        $proc = Get-Process -Name 'PhoneExperienceHost','YourPhoneApp' -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($proc) {
            [void][System.Reflection.Assembly]::LoadWithPartialName('System.Windows.Forms')
            [System.Windows.Forms.SendKeys]::SendWait('{ESC}')
            'ok'
        } else { 'no_process' }
        """
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, timeout=8,
        )
        return ActionResult(
            success=True, action=ActionType.DECLINE_CALL,
            message="Declining the call.",
        )
    except Exception as e:
        return ActionResult(
            success=False, action=ActionType.DECLINE_CALL,
            message=f"Could not decline call: {e}",
        )


def speak_on_behalf(message: Optional[str] = None) -> ActionResult:
    """
    Speak a message as if answering for the user.

    Windows cannot inject Bujji's voice into a cellular call (that needs
    Phone Link + mobile OS APIs). We open Phone Link and return spoken
    text so Bujji plays it on the PC speakers — use speakerphone / Phone Link
    audio so the caller can hear it.
    """
    answer_call()
    if not message or not message.strip():
        try:
            from core.identity import get_identity_manager
            name = get_identity_manager()._username or "the owner"
        except Exception:
            name = "the owner"
        text = (
            f"Hi, {name} can't come to the phone right now. "
            f"This is Bujji, their assistant. They will call you back."
        )
    else:
        text = message.strip()
    return ActionResult(
        success=True,
        action=ActionType.SPEAK_ON_CALL,
        message=(
            f"I'll speak this on your behalf over the speakers: {text} "
            "Put the call on speaker or Phone Link so the other person can hear me. "
            "Windows does not allow injecting audio into a cellular call from a desktop app."
        ),
        data={"speak_text": text},
    )
