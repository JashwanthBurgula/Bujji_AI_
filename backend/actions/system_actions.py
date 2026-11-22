"""
actions/system_actions.py — System-level actions (volume, lock, screenshot, search).
All local, no paid APIs.
"""
from __future__ import annotations

import logging
import os
import platform
import subprocess
import urllib.parse
import webbrowser

from actions.media_controls import MediaKey, send_media_key
from actions.models import ActionResult, ActionType

logger = logging.getLogger("bujji.actions.system")


def handle_system_action(action_type: str, **kwargs) -> ActionResult:
    """Dispatch system action by subtype string."""
    handlers = {
        "lock_screen":    lock_screen,
        "screenshot":     take_screenshot,
        "mute":           mute_audio,
        "volume_up":      volume_up,
        "volume_down":    volume_down,
        "search_web":     lambda: search_web(kwargs.get("query", "")),
    }
    fn = handlers.get(action_type)
    if fn:
        return fn()
    return ActionResult(
        success=False, action=ActionType.SYSTEM_ACTION,
        message=f"System action {action_type!r} is not supported yet.",
    )


def lock_screen() -> ActionResult:
    if platform.system() != "Windows":
        return ActionResult(
            success=True, action=ActionType.LOCK_SCREEN,
            message="[mock] Screen locked.",
        )
    try:
        subprocess.run(
            ["rundll32.exe", "user32.dll,LockWorkStation"],
            check=False, timeout=5,
        )
        return ActionResult(
            success=True, action=ActionType.LOCK_SCREEN,
            message="Screen locked.",
        )
    except Exception as e:
        return ActionResult(
            success=False, action=ActionType.LOCK_SCREEN,
            message=f"Could not lock screen: {e}",
        )


def take_screenshot() -> ActionResult:
    if platform.system() != "Windows":
        return ActionResult(
            success=True, action=ActionType.TAKE_SCREENSHOT,
            message="[mock] Screenshot taken.",
        )
    try:
        # Launch Windows 10/11 Screen Snipping overlay directly via official protocol
        os.startfile("ms-screenclip:")
        return ActionResult(
            success=True, action=ActionType.TAKE_SCREENSHOT,
            message="Screenshot tool opened. Select the area to capture.",
        )
    except Exception:
        try:
            subprocess.Popen(["explorer.exe", "ms-screenclip:"], shell=False)
            return ActionResult(
                success=True, action=ActionType.TAKE_SCREENSHOT,
                message="Screenshot tool opened. Select the area to capture.",
            )
        except Exception as e:
            return ActionResult(
                success=False, action=ActionType.TAKE_SCREENSHOT,
                message=f"Could not take screenshot: {e}",
            )


def mute_audio() -> ActionResult:
    try:
        from tools.system_tools import _get_master_volume_interface
        vol = _get_master_volume_interface()
        vol.SetMute(1, None)
        return ActionResult(
            success=True, action=ActionType.MUTE_AUDIO,
            message="Audio muted.",
        )
    except Exception as e:
        logger.warning("Direct hardware mute failed (%s), fallback to media key", e)
        ok = send_media_key(MediaKey.MUTE)
        return ActionResult(
            success=ok, action=ActionType.MUTE_AUDIO,
            message="Audio muted." if ok else "Could not mute audio.",
        )


def unmute_audio() -> ActionResult:
    try:
        from tools.system_tools import _get_master_volume_interface
        vol = _get_master_volume_interface()
        vol.SetMute(0, None)
        return ActionResult(
            success=True, action=ActionType.MUTE_AUDIO,
            message="Audio unmuted.",
        )
    except Exception as e:
        logger.warning("Direct hardware unmute failed (%s), fallback to media key", e)
        ok = send_media_key(MediaKey.MUTE)
        return ActionResult(
            success=ok, action=ActionType.MUTE_AUDIO,
            message="Audio unmuted." if ok else "Could not unmute audio.",
        )


def volume_up(delta: float = 0.10) -> ActionResult:
    try:
        from tools.system_tools import _get_master_volume_interface
        vol = _get_master_volume_interface()
        vol.SetMute(0, None)
        cur = vol.GetMasterVolumeLevelScalar()
        new_level = min(1.0, cur + delta)
        vol.SetMasterVolumeLevelScalar(new_level, None)
        pct = round(new_level * 100)
        return ActionResult(
            success=True, action=ActionType.CHANGE_VOLUME,
            message=f"Volume increased to {pct}%.",
        )
    except Exception:
        ok = send_media_key(MediaKey.VOLUME_UP)
        return ActionResult(
            success=ok, action=ActionType.CHANGE_VOLUME,
            message="Volume increased." if ok else "Could not change volume.",
        )


def volume_down(delta: float = 0.10) -> ActionResult:
    try:
        from tools.system_tools import _get_master_volume_interface
        vol = _get_master_volume_interface()
        cur = vol.GetMasterVolumeLevelScalar()
        new_level = max(0.0, cur - delta)
        vol.SetMasterVolumeLevelScalar(new_level, None)
        pct = round(new_level * 100)
        return ActionResult(
            success=True, action=ActionType.CHANGE_VOLUME,
            message=f"Volume decreased to {pct}%.",
        )
    except Exception:
        ok = send_media_key(MediaKey.VOLUME_DOWN)
        return ActionResult(
            success=ok, action=ActionType.CHANGE_VOLUME,
            message="Volume decreased." if ok else "Could not change volume.",
        )


def search_web(query: str) -> ActionResult:
    query = (query or "").strip()
    if not query:
        return ActionResult(
            success=False, action=ActionType.SEARCH_WEB,
            message="What should I search for?",
        )
    encoded = urllib.parse.quote(query)
    url = f"https://www.google.com/search?q={encoded}"
    try:
        webbrowser.open(url)
        return ActionResult(
            success=True, action=ActionType.SEARCH_WEB,
            target=query,
            message=f"Searching Google for {query!r}.",
            data={"url": url},
        )
    except Exception as e:
        return ActionResult(
            success=False, action=ActionType.SEARCH_WEB,
            message=f"Could not open search: {e}",
        )


def window_control(command: str, target: str = "") -> ActionResult:
    """Hands-free window operations: minimize, minimize_all, maximize, switch, close, focus."""
    cmd = (command or "").strip().lower()
    if platform.system() != "Windows":
        return ActionResult(
            success=True, action=ActionType.WINDOW_CONTROL, target=target or cmd,
            message=f"[mock] Window action {cmd} done.",
        )

    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()

        if cmd in ("minimize_all", "show_desktop"):
            from computer.windows_agent import windows_agent
            # Win+D toggles Show Desktop cleanly
            KEYEVENTF_KEYUP = 0x0002
            VK_LWIN, VK_D = 0x5B, 0x44
            user32.keybd_event(VK_LWIN, 0, 0, 0)
            user32.keybd_event(VK_D, 0, 0, 0)
            user32.keybd_event(VK_D, 0, KEYEVENTF_KEYUP, 0)
            user32.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)
            _ = windows_agent
            return ActionResult(success=True, action=ActionType.WINDOW_CONTROL, message="Minimized windows to show desktop.")

        if cmd == "minimize":
            if hwnd:
                user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
            return ActionResult(success=True, action=ActionType.WINDOW_CONTROL, message="Window minimized.")

        if cmd == "maximize":
            if hwnd:
                user32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE
            return ActionResult(success=True, action=ActionType.WINDOW_CONTROL, message="Window maximized.")

        if cmd == "close":
            from computer.windows_agent import windows_agent
            windows_agent.hotkey("alt", "f4")
            return ActionResult(success=True, action=ActionType.WINDOW_CONTROL, message="Closed current window.")

        if cmd == "focus" and target:
            from computer.windows_agent import windows_agent
            if windows_agent.focus_window(target):
                return ActionResult(success=True, action=ActionType.WINDOW_CONTROL, target=target, message=f"Switched to {target}.")
            from actions.app_launcher import launch_app
            return launch_app(target)

        if cmd == "switch":
            from computer.windows_agent import windows_agent
            windows_agent.hotkey("alt", "tab")
            return ActionResult(success=True, action=ActionType.WINDOW_CONTROL, message="Switched window.")

        return ActionResult(success=False, action=ActionType.WINDOW_CONTROL, message="Unsupported window command.")
    except Exception as e:
        return ActionResult(success=False, action=ActionType.WINDOW_CONTROL, message=f"Window action failed: {e}")


def scroll_screen(direction: str = "down") -> ActionResult:
    """Scroll active window/page up, down, top, or bottom hands-free."""
    d = (direction or "down").strip().lower()
    if platform.system() != "Windows":
        return ActionResult(success=True, action=ActionType.SCROLL, target=d, message=f"[mock] Scrolled {d}.")

    try:
        import ctypes
        if d in ("top", "bottom"):
            from pynput.keyboard import Controller as KbController, Key
            kb = KbController()
            target_key = Key.home if d == "top" else Key.end
            kb.press(Key.ctrl)
            kb.press(target_key)
            kb.release(target_key)
            kb.release(Key.ctrl)
            return ActionResult(success=True, action=ActionType.SCROLL, target=d, message=f"Scrolled to {d}.")
        delta = 480 if d == "up" else -480
        ctypes.windll.user32.mouse_event(0x0800, 0, 0, delta, 0)  # MOUSEEVENTF_WHEEL
        return ActionResult(success=True, action=ActionType.SCROLL, target=d, message=f"Scrolled {d}.")
    except Exception as e:
        return ActionResult(success=False, action=ActionType.SCROLL, message=f"Scroll failed: {e}")


def change_brightness(direction: str = "up", level: int | None = None) -> ActionResult:
    """Adjust Windows display brightness via WMI WmiMonitorBrightnessMethods."""
    if platform.system() != "Windows":
        msg = f"[mock] Brightness set to {level}%." if level is not None else f"[mock] Brightness {direction}."
        return ActionResult(success=True, action=ActionType.BRIGHTNESS, message=msg)

    try:
        if level is not None:
            pct = max(5, min(100, int(level)))
            ps = (
                f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods -ErrorAction Stop)"
                f".WmiSetBrightness(1, {pct})"
            )
            spoken = f"Brightness set to {pct}%."
        else:
            step = 15 if direction != "down" else -15
            ps = (
                "$b = (Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightness -ErrorAction Stop | Select-Object -First 1).CurrentBrightness;"
                f"$n = [Math]::Max(5, [Math]::Min(100, $b + ({step})));"
                "(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods -ErrorAction Stop).WmiSetBrightness(1, $n);"
                "Write-Output $n"
            )
            spoken = "Brightness increased." if direction != "down" else "Brightness decreased."

        res = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
            capture_output=True, text=True, timeout=6,
        )
        if res.returncode != 0:
            raise RuntimeError((res.stderr or "WMI brightness unavailable").strip())
        out = (res.stdout or "").strip().splitlines()
        if level is None and out and out[-1].isdigit():
            spoken = f"Brightness {'increased' if direction != 'down' else 'decreased'} to {out[-1]}%."
        return ActionResult(success=True, action=ActionType.BRIGHTNESS, message=spoken)
    except Exception as e:
        return ActionResult(success=False, action=ActionType.BRIGHTNESS, message=f"Could not adjust brightness: {e}")


def browser_nav(command: str) -> ActionResult:
    """Hands-free browser tab/navigation & key presses."""
    cmd = (command or "").strip().lower()
    if platform.system() != "Windows":
        return ActionResult(success=True, action=ActionType.BROWSER_NAV, target=cmd, message=f"[mock] {cmd} executed.")

    try:
        from computer.windows_agent import windows_agent
        mapping = {
            "new_tab": (("ctrl", "t"), "Opened new tab."),
            "close_tab": (("ctrl", "w"), "Closed tab."),
            "next_tab": (("ctrl", "tab"), "Switched to next tab."),
            "previous_tab": (("ctrl", "shift", "tab"), "Switched to previous tab."),
            "refresh": (("ctrl", "r"), "Refreshed page."),
            "go_back": (("alt", "left"), "Went back."),
            "enter": (("enter",), "Pressed Enter."),
            "escape": (("esc",), "Pressed Escape."),
            "space": (("space",), "Pressed Space."),
        }
        entry = mapping.get(cmd)
        if not entry:
            return ActionResult(success=False, action=ActionType.BROWSER_NAV, message="Unsupported navigation command.")
        keys, spoken = entry
        if len(keys) == 1:
            windows_agent.press_key(keys[0])
        else:
            windows_agent.hotkey(*keys)
        return ActionResult(success=True, action=ActionType.BROWSER_NAV, target=cmd, message=spoken)
    except Exception as e:
        return ActionResult(success=False, action=ActionType.BROWSER_NAV, message=f"Navigation failed: {e}")


def type_text_handsfree(text: str) -> ActionResult:
    """Dictate text directly into the currently focused field via clipboard paste."""
    clean = (text or "").strip()
    if not clean:
        return ActionResult(success=False, action=ActionType.TYPE_TEXT, message="What should I type?")
    if platform.system() != "Windows":
        return ActionResult(success=True, action=ActionType.TYPE_TEXT, target=clean, message=f"[mock] Typed {clean!r}.")

    try:
        from computer.windows_agent import windows_agent
        windows_agent.paste_text(clean)
        return ActionResult(success=True, action=ActionType.TYPE_TEXT, target=clean, message="Typed it for you.")
    except Exception as e:
        return ActionResult(success=False, action=ActionType.TYPE_TEXT, message=f"Could not type text: {e}")
