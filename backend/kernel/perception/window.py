"""L0 active-window probe (local-only, never records title/app if blocklisted)."""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, ConfigDict

logger = logging.getLogger("bujji.kernel.perception.window")


class ActiveWindowInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    hwnd: Optional[int] = None
    app_name: str = ""
    process_name: str = ""
    window_title: str = ""
    window_class: str = ""
    focused_control: str = ""
    is_password_field: bool = False


def get_active_window_info() -> ActiveWindowInfo:
    """Read foreground window metadata on Windows via ctypes/psutil (no screenshot, local only)."""
    if sys.platform != "win32":
        return ActiveWindowInfo()

    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ActiveWindowInfo()

        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(max(1, length + 1))
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value or ""

        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buf, 256)
        win_class = cls_buf.value or ""

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        app_name = ""
        if pid.value:
            try:
                import psutil

                proc = psutil.Process(pid.value)
                proc_name = proc.name() or ""
                app_name = Path(proc_name).stem if proc_name else ""
            except Exception:
                pass

        return ActiveWindowInfo(
            hwnd=int(hwnd),
            app_name=app_name,
            process_name=proc_name,
            window_title=title,
            window_class=win_class,
        )
    except Exception as exc:
        logger.debug("[Perception.L0] Foreground window probe failed: %s", exc)
        return ActiveWindowInfo()
