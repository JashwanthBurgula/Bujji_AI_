"""L2 local screenshot capture + optional local OCR adapter (never leaves laptop)."""

from __future__ import annotations

import logging
import sys
from typing import Optional

from pydantic import BaseModel, ConfigDict

logger = logging.getLogger("bujji.kernel.perception.ocr")


class L2OCRResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    available: bool = False
    text: str = ""
    char_count: int = 0
    width: int = 0
    height: int = 0
    engine: str = "none"


def capture_window_ocr(hwnd: Optional[int], *, max_chars: int = 2000) -> L2OCRResult:
    """Capture foreground window bitmap and run local OCR if pytesseract/easyocr is available."""
    if sys.platform != "win32" or not hwnd:
        return L2OCRResult()

    try:
        import ctypes
        from ctypes import wintypes

        import mss  # type: ignore[import-untyped]
        from PIL import Image

        rect = wintypes.RECT()
        if not ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return L2OCRResult()
        width = max(0, rect.right - rect.left)
        height = max(0, rect.bottom - rect.top)
        if width < 10 or height < 10:
            return L2OCRResult()

        with mss.mss() as sct:
            raw = sct.grab({"left": rect.left, "top": rect.top, "width": width, "height": height})
            img = Image.frombytes("RGB", raw.size, raw.rgb)

        # Lazy local OCR — keeps idle RAM low (<300MB target).
        try:
            import pytesseract  # type: ignore[import-untyped]

            extracted = (pytesseract.image_to_string(img) or "").strip()[:max_chars]
            return L2OCRResult(
                available=True,
                text=extracted,
                char_count=len(extracted),
                width=width,
                height=height,
                engine="pytesseract",
            )
        except Exception:
            return L2OCRResult(
                available=False,
                text="",
                char_count=0,
                width=width,
                height=height,
                engine="screenshot_only",
            )
    except Exception as exc:
        logger.debug("[Perception.L2] Window capture/OCR unavailable: %s", exc)
        return L2OCRResult()
