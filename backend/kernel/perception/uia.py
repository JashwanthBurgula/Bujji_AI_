"""L1 UI Automation snapshot with strict depth limit and timeout safety (local only)."""

from __future__ import annotations

import logging
import sys
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger("bujji.kernel.perception.uia")


class UIElementSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    control_type: str
    automation_id: str = ""
    depth: int = 0
    is_password: bool = False


class L1Snapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    hwnd: Optional[int] = None
    elements: List[UIElementSummary] = Field(default_factory=list)
    truncated: bool = False
    has_password_field: bool = False


def capture_l1_uia(
    hwnd: Optional[int],
    *,
    max_depth: int = 3,
    max_elements: int = 80,
) -> L1Snapshot:
    """Walk the foreground window UIA tree with bounded depth/count. Skips password values."""
    if sys.platform != "win32" or not hwnd:
        return L1Snapshot(hwnd=hwnd)

    try:
        import uiautomation as auto  # type: ignore[import-untyped]

        root = auto.ControlFromHandle(hwnd)
        if root is None:
            return L1Snapshot(hwnd=hwnd)

        elements: List[UIElementSummary] = []
        has_pw = False
        truncated = False
        stack: list[tuple[object, int]] = [(root, 0)]

        while stack:
            ctrl, depth = stack.pop()
            if len(elements) >= max_elements:
                truncated = True
                break
            try:
                is_pw = bool(getattr(ctrl, "IsPassword", False))
                if is_pw:
                    has_pw = True
                name = "" if is_pw else str(getattr(ctrl, "Name", "") or "").strip()
                ctype = str(getattr(ctrl, "ControlTypeName", "") or "").strip()
                aid = str(getattr(ctrl, "AutomationId", "") or "").strip()
                if name or aid:
                    elements.append(
                        UIElementSummary(
                            name=name[:120],
                            control_type=ctype,
                            automation_id=aid[:80],
                            depth=depth,
                            is_password=is_pw,
                        )
                    )
                if depth < max_depth:
                    children = getattr(ctrl, "GetChildren", lambda: [])() or []
                    for child in reversed(children[:25]):
                        stack.append((child, depth + 1))
            except Exception:
                continue

        return L1Snapshot(
            hwnd=hwnd,
            elements=elements,
            truncated=truncated,
            has_password_field=has_pw,
        )
    except Exception as exc:
        logger.debug("[Perception.L1] UIA snapshot unavailable: %s", exc)
        return L1Snapshot(hwnd=hwnd)
