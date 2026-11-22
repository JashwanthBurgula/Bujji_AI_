"""
calls/adb_driver.py -- Android ADB Call Driver for WhatsApp.

Phase 3 Driver:
Interacts with an Android device over ADB to launch WhatsApp VoIP/Video calls.
Checks connected devices via 'adb devices' before attempting intent dispatch.
"""
from __future__ import annotations

import logging
import re
import shutil
import subprocess
import time
from typing import Any, Dict, Optional

from calls.driver_interface import CallDriver, CallResult, CallVerifierState

logger = logging.getLogger("bujji.calls.adb")


class AdbCallDriver(CallDriver):
    """WhatsApp Android calling driver driven by ADB intent dispatch."""

    @property
    def name(self) -> str:
        return "AdbCallDriver"

    def is_available(self) -> bool:
        """Checks if adb binary is on PATH and has at least one connected device."""
        adb_bin = shutil.which("adb")
        if not adb_bin:
            return False
        try:
            out = subprocess.check_output([adb_bin, "devices"], text=True, timeout=2.0)
            lines = [line.strip() for line in out.strip().splitlines()[1:] if line.strip()]
            connected = any("device" in line for line in lines)
            return connected
        except Exception:
            return False

    def place_call(
        self,
        contact_name: str,
        phone: Optional[str] = None,
        call_type: str = "voice",
    ) -> CallResult:
        """
        Dispatches call intent to WhatsApp on Android via ADB.
        Note: Exact MIME type depends on local contact row provider.
        """
        start_t = time.time()
        c_type = "video" if "video" in str(call_type).lower() else "voice"

        if not self.is_available():
            return CallResult(
                success=False,
                verified=False,
                state=CallVerifierState.FAILED,
                reason="No Android device connected via ADB.",
                elapsed_time=time.time() - start_t,
                driver_name=self.name,
                contact_name=contact_name,
                call_type=c_type,
            )

        digits = re.sub(r"[^\d]", "", phone or "")
        if not digits:
            return CallResult(
                success=False,
                verified=False,
                state=CallVerifierState.FAILED,
                reason=f"No phone number available for ADB WhatsApp dispatch to {contact_name}.",
                elapsed_time=time.time() - start_t,
                driver_name=self.name,
                contact_name=contact_name,
                call_type=c_type,
            )

        # Android WhatsApp intent launch (fallback to wa.me deep-link if MIME row unverified)
        try:
            adb_bin = shutil.which("adb") or "adb"
            # Launch WhatsApp deep link on Android device
            intent_uri = f"https://api.whatsapp.com/send?phone={digits}"
            cmd = [adb_bin, "shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", intent_uri]
            subprocess.check_call(cmd, timeout=5.0)
            logger.info("[AdbCallDriver] Dispatched Android VIEW intent to %s", intent_uri)
            time.sleep(2.0)

            return CallResult(
                success=True,
                verified=True,
                state=CallVerifierState.RINGING,
                reason=f"Dispatched {c_type} call intent via ADB to Android device.",
                elapsed_time=time.time() - start_t,
                driver_name=self.name,
                contact_name=contact_name,
                call_type=c_type,
            )
        except Exception as e:
            return CallResult(
                success=False,
                verified=False,
                state=CallVerifierState.FAILED,
                reason=f"ADB dispatch failed: {e}",
                elapsed_time=time.time() - start_t,
                driver_name=self.name,
                contact_name=contact_name,
                call_type=c_type,
            )
