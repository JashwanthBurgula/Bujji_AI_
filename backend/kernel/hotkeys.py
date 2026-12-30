"""OS-level physical global hotkeys (approve, physical kill switch, text box toggle) via pynput."""

from __future__ import annotations

import logging
from typing import Callable, Dict, Optional

logger = logging.getLogger("bujji.kernel.hotkeys")

# Default bindings matching config/kernel.toml
DEFAULT_APPROVE_HOTKEY = "<ctrl>+<alt>+<shift>+a"
DEFAULT_KILL_HOTKEY = "<ctrl>+<alt>+<shift>+k"
DEFAULT_TEXT_HOTKEY = "<ctrl>+<alt>+<space>"


def to_pynput_combo(human_combo: str) -> str:
    """Convert 'Ctrl+Alt+Shift+K' into pynput syntax '<ctrl>+<alt>+<shift>+k'."""
    mods = {"ctrl", "alt", "shift", "cmd", "win", "space", "enter", "esc"}
    parts = [p.strip().lower() for p in (human_combo or "").split("+") if p.strip()]
    out = [f"<{p}>" if p in mods else p for p in parts]
    return "+".join(out)


class GlobalHotkeyManager:
    """Registers physical Windows hotkeys so kill/approve work even when the mic fails."""

    def __init__(
        self,
        *,
        on_approve: Optional[Callable[[], None]] = None,
        on_kill: Optional[Callable[[], None]] = None,
        on_text_input: Optional[Callable[[], None]] = None,
        approve_combo: str = DEFAULT_APPROVE_HOTKEY,
        kill_combo: str = DEFAULT_KILL_HOTKEY,
        text_combo: str = DEFAULT_TEXT_HOTKEY,
    ) -> None:
        self._callbacks: Dict[str, Callable[[], None]] = {}
        if on_approve is not None:
            self._callbacks[approve_combo] = on_approve
        if on_kill is not None:
            self._callbacks[kill_combo] = on_kill
        if on_text_input is not None:
            self._callbacks[text_combo] = on_text_input
        self._listener = None

    @property
    def registered_combos(self) -> list[str]:
        return list(self._callbacks.keys())

    def start(self) -> bool:
        if not self._callbacks:
            return False
        if self._listener is not None:
            return True
        try:
            from pynput import keyboard

            self._listener = keyboard.GlobalHotKeys(self._callbacks)
            self._listener.daemon = True
            self._listener.start()
            logger.info("[Hotkeys] Registered %d global hotkey(s).", len(self._callbacks))
            return True
        except Exception as exc:
            logger.warning("[Hotkeys] Could not register global hotkeys (%s).", exc)
            self._listener = None
            return False

    def stop(self) -> None:
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None
