"""
tools/screen_vision_tool.py — Bujji Screen Vision Tool.

Enables Bujji to "see" the user's screen using screenshot capture
and Google Gemini Multimodal Vision.

Spoken triggers:
  - "Bujji, look at my screen"
  - "Bujji, see my screen"
  - "Bujji, what's on my screen"
  - "Bujji, describe my screen"
  - "Bujji, can you see my screen"
  - "Bujji, screen chudu" / "screen meeda emundi"
"""
from __future__ import annotations

import io
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("bujji.tools.screen_vision")

SCREEN_VISION_KEYWORDS = [
    r"\b(?:look\s+at|see|check|view|inspect|read|describe|explain)\s+(?:my\s+)?screen\b",
    r"\bwhat(?:'?s|\s+is)\s+(?:on|in)\s+my\s+screen\b",
    r"\bwhat\s+(?:am\s+i|are\s+we)\s+looking\s+at\b",
    r"\bcan\s+you\s+see\s+my\s+screen\b",
    r"\bscreen\s+(?:chudu|choodu|lo\s+emundi|meeda\s+emundi|lo\s+emundhi)\b",
    r"\bwhat\s+do\s+you\s+see\s+(?:on\s+my\s+screen)?\b",
]

_INTENT_RE = re.compile(
    r"\b(?:look\s+at|see|check|view|inspect|read|describe|explain)\s+(?:my\s+)?screen\b"
    r"|\bwhat(?:'?s|\s+is)\s+(?:on|in)\s+(?:my\s+)?screen\b"
    r"|\bwhat\s+(?:am\s+i|are\s+we)\s+looking\s+at\b"
    r"|\bcan\s+you\s+see\s+my\s+screen\b"
    r"|\bscreen\s+(?:chudu|choodu|lo\s+emundi|meeda\s+emundi|lo\s+emundhi)\b"
    r"|\bwhat\s+do\s+you\s+see\b",
    re.IGNORECASE,
)


def _capture_desktop_screenshot() -> Optional[Any]:
    """
    Captures the primary desktop screen using fallback strategies:
      1. PIL ImageGrab (standard interactive Windows session)
      2. mss (alternative fast screen capture)
    Returns a PIL Image or None if desktop is inaccessible.
    """
    from PIL import Image, ImageGrab

    # Strategy 1: PIL ImageGrab
    try:
        img = ImageGrab.grab(all_screens=False)
        if img and img.size[0] > 0 and img.size[1] > 0:
            return img
    except Exception as exc:
        logger.debug("[ScreenVision] ImageGrab failed: %s; trying mss", exc)

    # Strategy 2: mss
    try:
        import mss
        with mss.MSS() as sct:
            monitor = sct.monitors[1]  # primary monitor
            sct_img = sct.grab(monitor)
            img = Image.frombytes("RGB", sct_img.size, sct_img.bgra, "raw", "BGRX")
            return img
    except Exception as exc:
        logger.warning("[ScreenVision] mss capture failed: %s", exc)

    return None


def _prepare_image_for_gemini(img: Any) -> bytes:
    """
    Resizes image to max 1280px width/height and compresses to optimized JPEG bytes
    (typically ~100-150 KB) for ultra-fast upload, low latency, and zero connection drops.
    """
    from PIL import Image

    if img.mode != "RGB":
        img = img.convert("RGB")

    max_dim = 1280
    w, h = img.size
    if w > max_dim or h > max_dim:
        scale = max_dim / max(w, h)
        new_w, new_h = int(w * scale), int(h * scale)
        img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=82, optimize=True)
    return buf.getvalue()


def screen_vision_handler(user_text: str) -> Optional[str]:
    """
    Entry point registered with ToolRouter.
    Captures the screen and uses Gemini Vision to describe it.
    """
    text = (user_text or "").strip()
    if not _INTENT_RE.search(text):
        return None

    logger.info("[ScreenVision] Screen seeing request triggered: %r", text)

    # 1. Capture screen
    raw_img = _capture_desktop_screenshot()
    if raw_img is None:
        logger.warning("[ScreenVision] Screen capture unavailable (session locked or headless)")
        return (
            "I cannot capture your screen right now. "
            "Please make sure your monitor is on and your Windows session is unlocked."
        )

    # 2. Optimize image to fast JPEG bytes
    jpeg_bytes = _prepare_image_for_gemini(raw_img)

    # 3. Call Gemini Vision with auto-retry
    api_key = os.getenv("GEMINI_API_KEY", "")
    if not api_key:
        return "I can see your screen, but my Gemini API key is not configured in backend/.env."

    model_name = os.getenv("LLM_MODEL", "gemini-3.1-flash-lite")

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)

    system_instruction = (
        "You are Bujji, an intelligent AI voice companion. "
        "The user has asked you to look at their computer screen. "
        "Analyze the provided screenshot and respond directly to what they asked. "
        "Give a concise, natural, 2-3 sentence spoken summary of what is open, "
        "the main application or website in focus, and key visible details. "
        "Do not use markdown formatting or bullet points; speak naturally."
    )

    user_prompt = f"User asked: '{text}'. What is currently on my screen?"
    img_part = types.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg")

    config = types.GenerateContentConfig(
        system_instruction=system_instruction,
        temperature=0.2,
    )

    last_exc = None
    for attempt in range(2):
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=[img_part, user_prompt],
                config=config,
            )
            reply = (resp.text or "").strip()
            if reply:
                logger.info("[ScreenVision] Screen vision reply received (len=%d)", len(reply))
                return reply
            return "I looked at your screen, but it appears mostly blank or inactive."

        except Exception as exc:
            last_exc = exc
            logger.warning("[ScreenVision] Vision call attempt %d failed: %s", attempt + 1, exc)
            if attempt == 0:
                time.sleep(1.0)
                continue

    err_msg = str(last_exc).lower() if last_exc else "unknown"
    if "429" in err_msg or "quota" in err_msg or "resource_exhausted" in err_msg:
        return "I took a look at your screen, but I am currently rate-limited by the API. Please try again in a few seconds."
    return f"I had trouble analyzing your screen: {last_exc}"
