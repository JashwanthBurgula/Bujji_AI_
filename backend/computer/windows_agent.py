"""
computer/windows_agent.py -- Windows OS Control for Bujji Computer Agent.

Capabilities:
- Process & window discovery (GetWindowText, EnumWindows via ctypes)
- Window geometry & bounding rectangle retrieval
- Native mouse positioning and clicking via Win32 events
- Focus window by title or executable via AttachThreadInput
- Text entry and keyboard simulation via pynput / ctypes
- Screenshot capture via PIL.ImageGrab
- Safe execution without destructive operations
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import logging
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pynput.keyboard import Controller as KeyboardController, Key
import env_setup

logger = logging.getLogger("bujji.computer.windows")


def _ensure_desktop_attached():
    """Attaches current thread to the interactive user desktop to prevent window isolation in background sessions."""
    try:
        user32 = ctypes.windll.user32
        hdesk = user32.OpenInputDesktop(0, False, 0x01FF)
        if hdesk:
            user32.SetThreadDesktop(hdesk)
    except Exception:
        pass


class WindowsAgent:
    """Controls the Windows desktop environment safely."""

    def __init__(self):
        # Enable Per-Monitor DPI awareness so coordinates and mouse clicks match 1:1 on scaled displays
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
        self.keyboard = KeyboardController()

    def get_open_windows(self) -> List[Dict[str, Any]]:
        """Return a list of currently visible top-level windows."""
        _ensure_desktop_attached()
        windows: List[Dict[str, Any]] = []

        EnumWindows = ctypes.windll.user32.EnumWindows
        EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
        GetWindowText = ctypes.windll.user32.GetWindowTextW
        GetWindowTextLength = ctypes.windll.user32.GetWindowTextLengthW
        IsWindowVisible = ctypes.windll.user32.IsWindowVisible

        def foreach_window(hwnd, lParam):
            if IsWindowVisible(hwnd):
                length = GetWindowTextLength(hwnd)
                if length > 0:
                    buff = ctypes.create_unicode_buffer(length + 1)
                    GetWindowText(hwnd, buff, length + 1)
                    title = buff.value.strip()
                    if title:
                        windows.append({"hwnd": hwnd, "title": title})
            return True

        try:
            EnumWindows(EnumWindowsProc(foreach_window), 0)
        except Exception as e:
            logger.error("Failed to enum windows: %s", e)
        return windows

    def find_window(self, search_text: str) -> Optional[Dict[str, Any]]:
        """Find a window whose title matches search_text."""
        q = search_text.lower()
        for w in self.get_open_windows():
            if q in w["title"].lower():
                return w
        return None

    def get_window_rect(self, hwnd_or_title: int | str) -> Optional[Dict[str, int]]:
        """Return the physical screen bounding rectangle for a window."""
        hwnd = None
        if isinstance(hwnd_or_title, str):
            found = self.find_window(hwnd_or_title)
            if found:
                hwnd = found["hwnd"]
        else:
            hwnd = hwnd_or_title

        if not hwnd:
            return None

        class RECT(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        rect = RECT()
        if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return {
                "left": int(rect.left),
                "top": int(rect.top),
                "right": int(rect.right),
                "bottom": int(rect.bottom),
                "width": int(rect.right - rect.left),
                "height": int(rect.bottom - rect.top),
            }
        return None

    def focus_window(self, hwnd_or_title: int | str) -> bool:
        """Bring a window to the foreground reliably using Windows API thread attachment."""
        _ensure_desktop_attached()
        hwnd = None
        if isinstance(hwnd_or_title, str):
            found = self.find_window(hwnd_or_title)
            if found:
                hwnd = found["hwnd"]
        else:
            hwnd = hwnd_or_title

        if not hwnd:
            logger.warning("Cannot focus window: %r not found", hwnd_or_title)
            return False

        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            SW_RESTORE = 9
            user32.ShowWindow(hwnd, SW_RESTORE)

            cur_thread = kernel32.GetCurrentThreadId()
            fg_hwnd = user32.GetForegroundWindow()
            fg_thread = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
            tgt_thread = user32.GetWindowThreadProcessId(hwnd, None)

            if cur_thread != tgt_thread and tgt_thread:
                user32.AttachThreadInput(cur_thread, tgt_thread, True)
            if fg_thread and fg_thread != tgt_thread:
                user32.AttachThreadInput(fg_thread, tgt_thread, True)

            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)

            if cur_thread != tgt_thread and tgt_thread:
                user32.AttachThreadInput(cur_thread, tgt_thread, False)
            if fg_thread and fg_thread != tgt_thread:
                user32.AttachThreadInput(fg_thread, tgt_thread, False)

            time.sleep(0.15)
            logger.info("Focused window hwnd=%s (%r)", hwnd, hwnd_or_title)
            return True
        except Exception as e:
            logger.error("Error focusing window %s: %s", hwnd, e)
            return False

    def maximize_window(self, hwnd_or_title: int | str) -> bool:
        """Maximize window to ensure coordinates and UI layout are 100% predictable."""
        _ensure_desktop_attached()
        hwnd = None
        if isinstance(hwnd_or_title, str):
            found = self.find_window(hwnd_or_title)
            if found:
                hwnd = found["hwnd"]
        else:
            hwnd = hwnd_or_title

        if not hwnd:
            return False
        try:
            user32 = ctypes.windll.user32
            SW_MAXIMIZE = 3
            user32.ShowWindow(hwnd, SW_MAXIMIZE)
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            time.sleep(0.2)
            logger.info("Maximized window hwnd=%s (%r)", hwnd, hwnd_or_title)
            return True
        except Exception as e:
            logger.error("Error maximizing window %s: %s", hwnd, e)
            return False

    def get_cursor_pos(self) -> Tuple[int, int]:
        """Get physical screen coordinates of mouse cursor."""
        _ensure_desktop_attached()
        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        pt = POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
        return 0, 0

    def move_cursor(self, x: int, y: int, smooth: bool = True, duration: float = 0.15) -> bool:
        """Move mouse cursor smoothly or instantly to (x, y)."""
        _ensure_desktop_attached()
        logger.info("Moving cursor to (%d, %d) [smooth=%s]", x, y, smooth)
        user32 = ctypes.windll.user32
        if not smooth or duration <= 0:
            user32.SetCursorPos(int(x), int(y))
            return True

        start_x, start_y = self.get_cursor_pos()
        steps = max(5, int(duration * 60))
        for i in range(1, steps + 1):
            t = i / steps
            # Smooth ease-out curve: 1 - (1 - t)^2
            ease = 1.0 - (1.0 - t) ** 2
            cur_x = int(start_x + (x - start_x) * ease)
            cur_y = int(start_y + (y - start_y) * ease)
            user32.SetCursorPos(cur_x, cur_y)
            time.sleep(duration / steps)
        user32.SetCursorPos(int(x), int(y))
        return True

    def click(self, x: Optional[int] = None, y: Optional[int] = None, button: str = "left", clicks: int = 1) -> bool:
        """Click at screen coordinates (x, y) or current cursor pos using native Win32 mouse events."""
        _ensure_desktop_attached()
        user32 = ctypes.windll.user32
        if x is not None and y is not None:
            user32.SetCursorPos(int(x), int(y))
            time.sleep(0.04)
        else:
            cur_x, cur_y = self.get_cursor_pos()
            x, y = cur_x, cur_y

        logger.info("Clicking at screen coordinates (%d, %d) [button=%s, clicks=%d]", x, y, button, clicks)
        try:
            is_right = (button.lower() == "right")
            down_flag = 0x0008 if is_right else 0x0002  # MOUSEEVENTF_RIGHTDOWN / LEFTDOWN
            up_flag   = 0x0010 if is_right else 0x0004  # MOUSEEVENTF_RIGHTUP / LEFTUP

            for _ in range(clicks):
                user32.mouse_event(down_flag, 0, 0, 0, 0)
                time.sleep(0.04)
                user32.mouse_event(up_flag, 0, 0, 0, 0)
                if clicks > 1:
                    time.sleep(0.08)
            return True
        except Exception as e:
            logger.warning("Win32 mouse_event click failed (%s); trying pynput fallback", e)
            try:
                from pynput.mouse import Controller as MouseController, Button
                m = MouseController()
                if x is not None and y is not None:
                    m.position = (x, y)
                time.sleep(0.05)
                btn = Button.right if button.lower() == "right" else Button.left
                m.click(btn, clicks)
                return True
            except Exception as e2:
                logger.error("pynput click also failed: %s", e2)
                return False

    def double_click(self, x: Optional[int] = None, y: Optional[int] = None) -> bool:
        """Perform a native double-click at (x, y) or current cursor location."""
        return self.click(x=x, y=y, button="left", clicks=2)

    def right_click(self, x: Optional[int] = None, y: Optional[int] = None) -> bool:
        """Perform a native right-click at (x, y) or current cursor location."""
        return self.click(x=x, y=y, button="right", clicks=1)

    def drag_cursor(self, start_x: int, start_y: int, end_x: int, end_y: int, duration: float = 0.25) -> bool:
        """Drag mouse cursor with left button held from (start_x, start_y) to (end_x, end_y)."""
        _ensure_desktop_attached()
        logger.info("Dragging mouse from (%d, %d) to (%d, %d)", start_x, start_y, end_x, end_y)
        user32 = ctypes.windll.user32
        user32.SetCursorPos(int(start_x), int(start_y))
        time.sleep(0.05)
        user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
        time.sleep(0.05)

        steps = max(5, int(duration * 60))
        for i in range(1, steps + 1):
            t = i / steps
            cur_x = int(start_x + (end_x - start_x) * t)
            cur_y = int(start_y + (end_y - start_y) * t)
            user32.SetCursorPos(cur_x, cur_y)
            time.sleep(duration / steps)

        user32.SetCursorPos(int(end_x), int(end_y))
        time.sleep(0.05)
        user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
        return True

    def scroll(self, direction: str = "down", amount: int = 3) -> bool:
        """Scroll vertical wheel at current cursor pos."""
        _ensure_desktop_attached()
        d = (direction or "down").lower()
        delta = -120 * amount if d == "down" else 120 * amount
        try:
            ctypes.windll.user32.mouse_event(0x0800, 0, 0, delta, 0)  # MOUSEEVENTF_WHEEL
            return True
        except Exception as e:
            logger.error("Scroll failed: %s", e)
            return False

    def open_and_type(self, app_name: str, text: str, submit: bool = False, delay: float = 0.8) -> bool:
        """Launch any app, wait for it to take foreground focus, and type/paste text directly into it."""
        from actions.app_launcher import launch_app
        logger.info("open_and_type: app=%r text_len=%d submit=%s", app_name, len(text), submit)
        res = launch_app(app_name)
        if not res.success:
            logger.warning("Could not launch app %r, will try typing into active window", app_name)
        time.sleep(delay)
        # Bring app window to focus if possible
        self.focus_window(app_name)
        time.sleep(0.2)
        # Paste or type text into the focused field
        if len(text) > 20:
            self.paste_text(text)
        else:
            self.type_text(text)
        if submit:
            time.sleep(0.1)
            self.press_key("enter")
        return True

    def type_text(self, text: str, delay_between_keys: float = 0.01) -> None:
        """Type text into the currently active focused element."""
        logger.info("Typing %d characters", len(text))
        for char in text:
            self.keyboard.type(char)
            if delay_between_keys > 0:
                time.sleep(delay_between_keys)

    def paste_text(self, text: str) -> None:
        """Paste text via Windows clipboard + Ctrl+V (faster and immune to key dropping in WinUI)."""
        logger.info("Pasting text (%d chars) via clipboard", len(text))
        try:
            import win32clipboard
            win32clipboard.OpenClipboard()
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardText(text, win32clipboard.CF_UNICODETEXT)
            win32clipboard.CloseClipboard()
            self.hotkey("ctrl", "v")
            time.sleep(0.1)
        except Exception:
            self.type_text(text)

    def type_text_anywhere(self, text: str) -> None:
        """
        Universal text entry that types anywhere the user is currently focused
        (Antigravity boards, VS Code, browsers, Notepad, chatboxes, search bars).
        Uses clipboard paste with Win32 SendInput Unicode fallback.
        """
        _ensure_desktop_attached()
        clean = (text or "").strip()
        if not clean:
            return

        logger.info("Universal typing: %r (%d chars) into active focus", clean, len(clean))
        # Primary strategy: Native Win32 Clipboard + Ctrl+V
        try:
            import win32clipboard
            win32clipboard.OpenClipboard()
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardText(clean, win32clipboard.CF_UNICODETEXT)
            win32clipboard.CloseClipboard()
            time.sleep(0.04)
            self.hotkey("ctrl", "v")
            time.sleep(0.08)
            return
        except Exception as e:
            logger.debug("Clipboard paste failed (%s), falling back to SendInput", e)

        # Secondary strategy: Direct Win32 Unicode keystroke injection
        try:
            user32 = ctypes.windll.user32
            for ch in clean:
                code = ord(ch)
                # KEYEVENTF_UNICODE = 0x0004, KEYEVENTF_KEYUP = 0x0002
                user32.keybd_event(0, code, 0x0004, 0)
                time.sleep(0.01)
                user32.keybd_event(0, code, 0x0004 | 0x0002, 0)
            return
        except Exception as e:
            logger.debug("Win32 keybd_event failed (%s), falling back to pynput", e)

        # Tertiary fallback: pynput controller
        self.type_text(clean)

    def press_key(self, key_name: str) -> bool:
        """Press a special key (e.g. 'enter', 'f5', 'home', 'end', 'left', 'right')."""
        key_map = {
            "enter": Key.enter,
            "return": Key.enter,
            "tab": Key.tab,
            "esc": Key.esc,
            "escape": Key.esc,
            "space": Key.space,
            "backspace": Key.backspace,
            "delete": Key.delete,
            "insert": Key.insert,
            "home": Key.home,
            "end": Key.end,
            "page_up": Key.page_up,
            "pageup": Key.page_up,
            "pgup": Key.page_up,
            "page_down": Key.page_down,
            "pagedown": Key.page_down,
            "pgdn": Key.page_down,
            "up": Key.up,
            "down": Key.down,
            "left": Key.left,
            "right": Key.right,
            "f1": Key.f1,
            "f2": Key.f2,
            "f3": Key.f3,
            "f4": Key.f4,
            "f5": Key.f5,
            "f6": Key.f6,
            "f7": Key.f7,
            "f8": Key.f8,
            "f9": Key.f9,
            "f10": Key.f10,
            "f11": Key.f11,
            "f12": Key.f12,
        }
        norm = (key_name or "").strip().lower()
        k = key_map.get(norm)
        if k:
            self.keyboard.press(k)
            time.sleep(0.03)
            self.keyboard.release(k)
            logger.debug("Pressed special key: %s", norm)
            return True
        if len(norm) == 1:
            self.keyboard.type(key_name)
            return True
        logger.warning("Unknown special key requested: %r (refusing to type literal text)", key_name)
        return False

    def hotkey(self, *keys: str) -> None:
        """Simulate pressing multiple keys simultaneously (e.g. hotkey('ctrl', 'f'))."""
        key_map = {
            "ctrl": Key.ctrl,
            "control": Key.ctrl,
            "alt": Key.alt,
            "shift": Key.shift,
            "enter": Key.enter,
            "return": Key.enter,
            "tab": Key.tab,
            "esc": Key.esc,
            "escape": Key.esc,
            "space": Key.space,
            "backspace": Key.backspace,
            "delete": Key.delete,
            "home": Key.home,
            "end": Key.end,
            "page_up": Key.page_up,
            "page_down": Key.page_down,
            "up": Key.up,
            "down": Key.down,
            "left": Key.left,
            "right": Key.right,
            "f1": Key.f1,
            "f2": Key.f2,
            "f3": Key.f3,
            "f4": Key.f4,
            "f5": Key.f5,
            "f6": Key.f6,
            "f7": Key.f7,
            "f8": Key.f8,
            "f9": Key.f9,
            "f10": Key.f10,
            "f11": Key.f11,
            "f12": Key.f12,
        }
        resolved = [key_map.get(k.lower(), k.lower()) for k in keys]
        for k in resolved:
            self.keyboard.press(k)
        time.sleep(0.05)
        for k in reversed(resolved):
            self.keyboard.release(k)
        time.sleep(0.05)

    def take_screenshot(self, save_path: Optional[Path] = None) -> Path:
        """Capture full screen and save as PNG."""
        from PIL import ImageGrab

        dest = save_path or (env_setup.TEMP_DIR / f"screenshot_{int(time.time())}.png")
        dest.parent.mkdir(parents=True, exist_ok=True)
        img = ImageGrab.grab()
        img.save(str(dest), format="PNG")
        logger.info("Saved screenshot to %s", dest)
        return dest


# Global singleton
windows_agent = WindowsAgent()
