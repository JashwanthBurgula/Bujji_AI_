"""
verification/verifier.py -- Verification primitives for actions and UI states.

Validates that real-world side effects actually took place:
- Process / Window existence
- Browser URL / DOM state
- WhatsApp message delivery
- File creation and process output
"""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional

from computer.windows_agent import windows_agent

logger = logging.getLogger("bujji.verification.verifier")


class Verifier:
    """Verifies that executed actions actually altered system state."""

    def verify_window_exists(self, title_or_keyword: str, timeout_seconds: float = 2.0) -> bool:
        """Check if a window matching title_or_keyword exists."""
        start = time.time()
        while time.time() - start < timeout_seconds:
            win = windows_agent.find_window(title_or_keyword)
            if win:
                logger.info("[Verifier] Window verified: %r (hwnd=%s)", win["title"], win["hwnd"])
                return True
            time.sleep(0.2)
        logger.warning("[Verifier] Window verification timed out for %r", title_or_keyword)
        return False

    def verify_file_created(self, file_path: Path | str, timeout_seconds: float = 2.0) -> bool:
        """Verify that a file exists on disk and is non-empty."""
        p = Path(file_path)
        start = time.time()
        while time.time() - start < timeout_seconds:
            if p.exists() and p.stat().st_size > 0:
                logger.info("[Verifier] File verified: %s (%d bytes)", p, p.stat().st_size)
                return True
            time.sleep(0.2)
        logger.warning("[Verifier] File verification timed out for %s", file_path)
        return False

    def verify_browser_state(self, expected_url_keyword: str) -> bool:
        """Verify browser reached the expected domain or page."""
        from computer.browser_agent import browser_agent
        if not browser_agent._is_ready or not browser_agent._page:
            return False
        curr_url = browser_agent._page.url
        is_ok = expected_url_keyword.lower() in curr_url.lower()
        logger.info("[Verifier] Browser URL verified: %s in %s -> %s", expected_url_keyword, curr_url, is_ok)
        return is_ok


# Global singleton
verifier = Verifier()
