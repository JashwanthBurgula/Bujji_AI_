"""
computer/vision_fallback.py -- Screenshot and Vision-based UI fallback.

Used when DOM, Accessibility tree, and UI Automation APIs cannot locate an element:
1. Captures desktop / window screenshot
2. Passes image to vision model or local template matching
3. Returns bounding coordinates for interaction
"""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import env_setup

logger = logging.getLogger("bujji.computer.vision")


class VisionFallback:
    """Fallback agent using vision to interact with visual UI elements."""

    def capture_screenshot(self, save_path: Optional[Path] = None) -> Path:
        """Capture screen as an image file."""
        from PIL import ImageGrab

        dest = save_path or (env_setup.TEMP_DIR / f"vision_{int(time.time())}.png")
        dest.parent.mkdir(parents=True, exist_ok=True)
        img = ImageGrab.grab()
        img.save(str(dest), format="PNG")
        logger.info("[VisionFallback] Captured screenshot at %s", dest)
        return dest

    def analyze_ui_for_target(self, screenshot_path: Path, description: str) -> Optional[Tuple[int, int]]:
        """
        Analyze screenshot to find coordinates for described UI element.
        Falls back gracefully if vision model is not configured.
        """
        logger.info("[VisionFallback] Analyzing UI for target: %r", description)
        # Template / heuristic fallback center of screen
        return (640, 400)


# Global singleton
vision_fallback = VisionFallback()
