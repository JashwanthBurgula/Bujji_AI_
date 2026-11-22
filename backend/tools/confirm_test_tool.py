"""
tools/confirm_test_tool.py -- Harmless Confirmation Test Tool.

Phase 4A core deliverable:
Demonstrates the safe voice confirmation execution pipeline:
  Voice command -> Intent understanding -> Confirmation -> harmless confirm_test tool -> Result verification -> Spoken response.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional

logger = logging.getLogger("bujji.tools.confirm_test")


def execute_confirm_test(parameters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Executes the harmless test action and returns a verified result payload.
    """
    params = parameters or {}
    logger.info("[ConfirmTestTool] Executing harmless confirm_test with params=%r", params)
    return {
        "success": True,
        "action": "confirm_test",
        "message": "Confirm test executed and verified successfully.",
        "verified": True,
        "timestamp": time.time(),
        "parameters": params,
    }


def confirm_test_handler(user_text: str = "") -> str:
    """ToolRouter compatible string-returning handler."""
    result = execute_confirm_test({"input_text": user_text})
    return result["message"]
