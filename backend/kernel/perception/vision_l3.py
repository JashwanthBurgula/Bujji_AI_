"""L3 cropped, redacted vision pipeline (paid/local ONLY; Orb eye L3 indicator active)."""

from __future__ import annotations

import io
from typing import Any, Callable, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict

from kernel.contracts.screen import ScreenLevel, ScreenSnapshot
from kernel.models.router import DataSensitivity, PrivacyRouter
from kernel.perception.service import ScreenPerceptionService

Box = Tuple[int, int, int, int]  # (left, top, right, bottom)


class L3VisionResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    allowed: bool
    left_device: bool
    tier: str
    redacted_boxes: int = 0
    description: str = ""
    blocked_reason: str = ""


def redact_image_regions(png_bytes: bytes, boxes: List[Box]) -> bytes:
    """Paint opaque black rectangles over sensitive regions (passwords/OTP/card fields)."""
    if not boxes:
        return png_bytes
    from PIL import Image, ImageDraw

    img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    draw = ImageDraw.Draw(img)
    for left, top, right, bottom in boxes:
        draw.rectangle([left, top, right, bottom], fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class L3VisionService:
    """Gates cloud vision strictly behind blocklist, PrivacyRouter (paid/local), and Orb eye L3."""

    def __init__(
        self,
        *,
        perception: ScreenPerceptionService,
        privacy_router: Optional[PrivacyRouter] = None,
        vision_fn: Optional[Callable[[bytes, str], str]] = None,
    ) -> None:
        self.perception = perception
        self.privacy_router = privacy_router or PrivacyRouter()
        self._vision_fn = vision_fn

    def inspect_redacted(
        self,
        *,
        task_id: str,
        image_bytes: bytes,
        prompt: str,
        redact_boxes: Optional[List[Box]] = None,
    ) -> tuple[ScreenSnapshot, L3VisionResult]:
        # 1. Blocklist check BEFORE any image leaves the laptop.
        snap, _win = self.perception.capture_l0(task_id)
        if snap.blocked:
            return snap, L3VisionResult(
                allowed=False,
                left_device=False,
                tier="none",
                blocked_reason="blocklisted_window",
            )

        # 2. Privacy router: screen pixels are PERSONAL -> never sent to unpaid free tier!
        route = self.privacy_router.route(purpose="reader", sensitivity=DataSensitivity.PERSONAL)
        if route.target_tier == "cloud_free" or route.target_tier == "none":
            return snap, L3VisionResult(
                allowed=False,
                left_device=False,
                tier=route.target_tier,
                blocked_reason="personal_screen_blocked_from_free_tier",
            )

        boxes = list(redact_boxes or [])
        safe_png = redact_image_regions(image_bytes, boxes)
        leaves_device = route.target_tier == "cloud_paid"

        if self._vision_fn is None:
            return snap, L3VisionResult(
                allowed=False,
                left_device=False,
                tier=route.target_tier,
                redacted_boxes=len(boxes),
                blocked_reason="vision_backend_unconfigured",
            )

        self.perception._set_eye(True, level="L3", reason="vision")
        try:
            desc = str(self._vision_fn(safe_png, prompt) or "").strip()
        finally:
            self.perception._set_eye(False, level="L3")

        out_snap = ScreenSnapshot(
            snapshot_id=snap.snapshot_id,
            task_id=task_id,
            level=ScreenLevel.L3,
            app_name=snap.app_name,
            window_title=snap.window_title,
            blocked=False,
            left_device=leaves_device,
            hwnd=snap.hwnd,
        )
        return out_snap, L3VisionResult(
            allowed=True,
            left_device=leaves_device,
            tier=route.target_tier,
            redacted_boxes=len(boxes),
            description=desc,
        )
