"""
computer/vision_click.py -- Semantic Visual & OS Element Locator and Clicker.

Enables Bujji to click, move cursor, or interact with ANY UI element on the screen:
1. "Bujji click on Biriyani"
2. "Bujji click close button" / "move cursor to close button"
3. "Bujji click search" / "click on submit" / "click play"

Uses a two-tier localization hierarchy:
- Tier 1: Fast Win32 UI Automation (UIA) traversing active window & desktop controls.
- Tier 2: Multimodal Gemini Vision grounding analyzing a real screenshot to find pixel (x, y).
"""
from __future__ import annotations

import io
import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from computer.windows_agent import windows_agent

logger = logging.getLogger("bujji.computer.vision_click")


def clean_target_name(raw: str) -> str:
    """Cleans conversational fillers from target name."""
    t = (raw or "").strip()
    t = re.sub(r"^(?:the\s+|on\s+|at\s+|to\s+)", "", t, flags=re.I).strip()
    t = re.sub(r"\s+(?:please|now|button|icon|option)$", "", t, flags=re.I).strip()
    return t or raw.strip()


def find_element_via_uia(target_name: str) -> Optional[Tuple[int, int]]:
    """
    Scans the active foreground window and desktop using Windows UI Automation.
    Returns (center_x, center_y) if a matching element or button is found.
    """
    clean = clean_target_name(target_name).lower()

    # Fast path for standard titlebar window controls via active foreground window handle
    try:
        import win32gui
        hwnd = win32gui.GetForegroundWindow()
        if hwnd:
            wr = win32gui.GetWindowRect(hwnd)
            if wr and (wr[2] - wr[0]) > 100:
                if any(w in clean for w in ("close", "exit", "quit")):
                    return wr[2] - 25, wr[1] + 15
                if any(w in clean for w in ("minimize", "min")):
                    return wr[2] - 75, wr[1] + 15
                if any(w in clean for w in ("maximize", "max")):
                    return wr[2] - 50, wr[1] + 15
    except Exception:
        pass

    try:
        import uiautomation as auto
        windows_agent._ensure_desktop_attached()

        fg_win = auto.GetForegroundControl()
        if not fg_win or not fg_win.Exists(0, 0):
            fg_win = auto.GetRootControl()

        win_rect = fg_win.BoundingRectangle

        # Special casing for standard titlebar buttons (Close, Minimize, Maximize)
        if any(w in clean for w in ("close", "exit", "quit")):
            # 1. Try finding UIA Close button
            for c in fg_win.GetChildren():
                if c.ControlType == auto.ControlType.ButtonControl and (c.Name == "Close" or c.AutomationId == "Close"):
                    r = c.BoundingRectangle
                    if r:
                        return (r.left + r.right) // 2, (r.top + r.bottom) // 2
            # 2. Geometry fallback for active window titlebar top-right
            if win_rect and (win_rect.right - win_rect.left) > 100:
                return win_rect.right - 25, win_rect.top + 15

        if any(w in clean for w in ("minimize", "min")):
            if win_rect and (win_rect.right - win_rect.left) > 100:
                return win_rect.right - 75, win_rect.top + 15

        if any(w in clean for w in ("maximize", "max")):
            if win_rect and (win_rect.right - win_rect.left) > 100:
                return win_rect.right - 50, win_rect.top + 15

        # General search through controls in active window (max depth 6)
        def _search_tree(ctrl: Any, depth: int = 0) -> Optional[Tuple[int, int]]:
            if depth > 6:
                return None
            try:
                name = (ctrl.Name or "").strip().lower()
                auto_id = (ctrl.AutomationId or "").strip().lower()
                if clean in name or (len(clean) >= 3 and clean in auto_id):
                    r = ctrl.BoundingRectangle
                    if r and (r.right - r.left) > 4 and (r.bottom - r.top) > 4:
                        cx = (r.left + r.right) // 2
                        cy = (r.top + r.bottom) // 2
                        logger.info("[VisionClick] UIA matched %r at (%d, %d)", ctrl.Name, cx, cy)
                        return cx, cy

                for child in ctrl.GetChildren():
                    found = _search_tree(child, depth + 1)
                    if found:
                        return found
            except Exception:
                pass
            return None

        found_coords = _search_tree(fg_win)
        if found_coords:
            return found_coords

    except Exception as e:
        logger.debug("[VisionClick] UIA search error: %s", e)

    return None


def find_element_via_gemini_vision(target_name: str) -> Optional[Tuple[int, int]]:
    """
    Captures the live desktop screen and queries Gemini Vision to detect the exact
    pixel coordinates of the target element (e.g. food card, web link, or icon).
    """
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        logger.debug("[VisionClick] No GEMINI_API_KEY for vision grounding")
        return None

    # Capture desktop screenshot using screen_vision_tool helper
    try:
        from tools.screen_vision_tool import _capture_desktop_screenshot, _prepare_image_for_gemini
        img = _capture_desktop_screenshot()
        if img is None:
            return None

        orig_w, orig_h = img.size
        jpeg_bytes = _prepare_image_for_gemini(img)

        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

        prompt = (
            f"You are a computer vision OS agent controlling a Windows laptop desktop.\n"
            f"The user wants to click or move to: '{target_name}'.\n"
            f"Inspect this screenshot of the screen.\n"
            f"Locate the visual element, button, text, dish, card, or icon corresponding to '{target_name}'.\n"
            f"Calculate the exact (x, y) pixel coordinates of the CENTER of this element based on the original resolution {orig_w}x{orig_h}.\n"
            f"Return ONLY a raw JSON object with no markdown fences:\n"
            f'{{"found": true, "x": <integer>, "y": <integer>, "label": "<element description>"}}\n'
            f'or\n'
            f'{{"found": false, "reason": "<why not found>"}}'
        )

        img_part = types.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg")
        resp = client.models.generate_content(
            model=model_name,
            contents=[prompt, img_part],
        )

        if resp.text:
            text = resp.text.strip()
            # Clean markdown code blocks if model wrapped output in ```json
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
            data = json.loads(text)
            if data.get("found") and "x" in data and "y" in data:
                cx, cy = int(data["x"]), int(data["y"])
                logger.info("[VisionClick] Gemini Vision grounded %r at (%d, %d)", target_name, cx, cy)
                return cx, cy

    except Exception as e:
        logger.debug("[VisionClick] Gemini Vision grounding failed: %s", e)

    return None


def locate_and_act(target_name: str, action: str = "click") -> Tuple[bool, Optional[Tuple[int, int]], str]:
    """
    Locates any named UI element on the screen and performs mouse action ('click', 'move', 'double_click').
    Returns (success, (x, y), message).
    """
    raw_target = (target_name or "").strip()
    if not raw_target:
        return False, None, "Sir, please tell me what you would like me to click on."

    clean_target = clean_target_name(raw_target)
    logger.info("[VisionClick] Locating %r (clean: %r) for action=%s", raw_target, clean_target, action)

    # 1. Try fast UIA
    coords = find_element_via_uia(clean_target)

    # 2. Try multimodal Gemini Vision
    if coords is None:
        coords = find_element_via_gemini_vision(clean_target)

    if coords is not None:
        cx, cy = coords
        windows_agent.move_cursor(cx, cy, smooth=True, duration=0.18)
        time.sleep(0.05)

        if action == "click":
            windows_agent.click(cx, cy, button="left")
            msg = f"Located '{clean_target}' on your screen and clicked it at coordinates ({cx}, {cy}), Sir."
        elif action == "double_click":
            windows_agent.double_click(cx, cy)
            msg = f"Located '{clean_target}' and double-clicked it, Sir."
        elif action == "right_click":
            windows_agent.right_click(cx, cy)
            msg = f"Located '{clean_target}' and right-clicked it, Sir."
        elif action == "move":
            msg = f"Moved the mouse cursor directly to '{clean_target}' at coordinates ({cx}, {cy}), Sir."
        else:
            windows_agent.click(cx, cy)
            msg = f"Clicked '{clean_target}', Sir."

        return True, coords, msg

    # Fallback if element could not be found visually
    return (
        False,
        None,
        f"Sir, I scanned your active screen and controls, but couldn't locate '{clean_target}'. Please make sure it is currently visible on your display.",
    )
