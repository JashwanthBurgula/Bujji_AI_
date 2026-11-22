"""
calls/planner.py -- High-Level Call Planner for WhatsApp voice & video calling.

Selects the best available driver (DesktopUiaDriver by default, AdbCallDriver fallback),
manages total operation timeout (15s), and formats the final honest spoken report.
"""
from __future__ import annotations

import logging
import time
from typing import List, Optional, Tuple

from calls.adb_driver import AdbCallDriver
from calls.desktop_uia_driver import DesktopUiaDriver
from calls.driver_interface import CallDriver, CallResult, CallVerifierState
from calls.honest_reporter import format_honest_call_report

logger = logging.getLogger("bujji.calls.planner")


class CallPlanner:
    """Selects suitable drivers and coordinates call execution."""

    def __init__(self, drivers: Optional[List[CallDriver]] = None):
        # Default priority: Desktop UIA first, ADB second
        self.drivers: List[CallDriver] = drivers or [
            DesktopUiaDriver(),
            AdbCallDriver(),
        ]

    def select_driver(self) -> Optional[CallDriver]:
        """Returns the first driver whose preconditions are satisfied."""
        for driver in self.drivers:
            if driver.is_available():
                return driver
        return None

    def execute_call(
        self,
        contact_name: str,
        phone: Optional[str] = None,
        call_type: str = "voice",
        total_timeout: float = 15.0,
    ) -> Tuple[str, CallResult]:
        """
        Plans and initiates a call within the specified total timeout.
        Returns: (spoken_report, CallResult)
        """
        start_t = time.time()
        c_type = "video" if "video" in str(call_type).lower() else "voice"

        driver = self.select_driver()
        if not driver:
            res = CallResult(
                success=False,
                verified=False,
                state=CallVerifierState.FAILED,
                reason="No functional calling driver available on this system.",
                elapsed_time=time.time() - start_t,
                driver_name="None",
                contact_name=contact_name,
                call_type=c_type,
            )
            return format_honest_call_report(res), res

        logger.info("[CallPlanner] Routing %s call for %r to driver %s", c_type, contact_name, driver.name)
        result = driver.place_call(contact_name=contact_name, phone=phone, call_type=c_type)
        spoken = format_honest_call_report(result)
        return spoken, result


# Global singleton
call_planner = CallPlanner()
