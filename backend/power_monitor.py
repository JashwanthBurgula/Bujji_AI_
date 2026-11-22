"""
power_monitor.py -- Windows Sleep / Modern Standby / Lid-Open / Unlock Monitor.

On Windows 11 laptops with Modern Standby (S0 Low Power Idle), closing the lid
or sleeping suspends audio hardware without terminating processes. When the
laptop reopens or unlocks, this monitor invokes ``on_resume(reason)`` so Bujji
can immediately refresh PortAudio / Vosk microphone streams and stay responsive.
"""
from __future__ import annotations

import logging
import sys
import threading
import time
from typing import Callable, Optional

logger = logging.getLogger("bujji.power_monitor")

_WM_CLOSE = 0x0010
_WM_DESTROY = 0x0002
_WM_QUIT = 0x0012
_WM_POWERBROADCAST = 0x0218
_WM_WTSSESSION_CHANGE = 0x02B1

_PBT_APMRESUMESUSPEND = 0x0007
_PBT_APMRESUMEAUTOMATIC = 0x0012
_PBT_POWERSETTINGCHANGE = 0x8013

_WTS_CONSOLE_CONNECT = 0x1
_WTS_SESSION_UNLOCK = 0x8
_NOTIFY_FOR_THIS_SESSION = 0x0


class WindowsPowerMonitor:
    """Listens for Windows Sleep/Modern-Standby resume, display-on, and unlock events."""

    def __init__(
        self,
        on_resume: Callable[[str], None],
        debounce_s: float = 2.0,
    ) -> None:
        self._on_resume = on_resume
        self._debounce_s = debounce_s
        self._last_fire: float = 0.0
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._hwnd = None

    def _emit_resume(self, reason: str) -> None:
        now = time.monotonic()
        with self._lock:
            if (now - self._last_fire) < self._debounce_s:
                return
            self._last_fire = now

        def _dispatch():
            try:
                self._on_resume(reason)
            except Exception as exc:
                logger.warning("[PowerMonitor] on_resume error (%s): %s", reason, exc)

        threading.Thread(
            target=_dispatch,
            name="bujji-power-resume-cb",
            daemon=True,
        ).start()

    def start(self) -> None:
        if sys.platform != "win32":
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="bujji-power-monitor",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if sys.platform == "win32" and self._hwnd:
            try:
                import ctypes
                ctypes.windll.user32.PostMessageW(self._hwnd, _WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None

    def _run_loop(self) -> None:
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            wtsapi32 = ctypes.windll.wtsapi32

            LRESULT = ctypes.c_ssize_t
            WNDPROC = ctypes.WINFUNCTYPE(
                LRESULT,
                wintypes.HWND,
                wintypes.UINT,
                wintypes.WPARAM,
                wintypes.LPARAM,
            )

            class GUID(ctypes.Structure):
                _fields_ = [
                    ("Data1", wintypes.DWORD),
                    ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8),
                ]

            class POWERBROADCAST_SETTING(ctypes.Structure):
                _fields_ = [
                    ("PowerSetting", GUID),
                    ("DataLength", wintypes.DWORD),
                    ("Data", ctypes.c_ubyte * 1),
                ]

            class WNDCLASSEXW(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.UINT),
                    ("style", wintypes.UINT),
                    ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE),
                    ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE),
                    ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR),
                    ("lpszClassName", wintypes.LPCWSTR),
                    ("hIconSm", wintypes.HICON),
                ]

            # GUID_CONSOLE_DISPLAY_STATE: {6FE69556-704A-47A0-8F24-C28D936FDA47}
            guid_display = GUID(
                0x6FE69556,
                0x704A,
                0x47A0,
                (ctypes.c_ubyte * 8)(0x8F, 0x24, 0xC2, 0x8D, 0x93, 0x6F, 0xDA, 0x47),
            )

            user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.DefWindowProcW.restype = LRESULT

            def _wnd_proc(hwnd, msg, wparam, lparam):
                if msg == _WM_POWERBROADCAST:
                    if wparam == _PBT_APMRESUMEAUTOMATIC:
                        self._emit_resume("PBT_APMRESUMEAUTOMATIC")
                    elif wparam == _PBT_APMRESUMESUSPEND:
                        self._emit_resume("PBT_APMRESUMESUSPEND")
                    elif wparam == _PBT_POWERSETTINGCHANGE and lparam:
                        setting = ctypes.cast(lparam, ctypes.POINTER(POWERBROADCAST_SETTING)).contents
                        if (
                            setting.PowerSetting.Data1 == guid_display.Data1
                            and setting.DataLength >= 1
                            and setting.Data[0] == 1
                        ):
                            self._emit_resume("CONSOLE_DISPLAY_ON")
                elif msg == _WM_WTSSESSION_CHANGE:
                    if wparam == _WTS_SESSION_UNLOCK:
                        self._emit_resume("WTS_SESSION_UNLOCK")
                    elif wparam == _WTS_CONSOLE_CONNECT:
                        self._emit_resume("WTS_CONSOLE_CONNECT")
                elif msg == _WM_CLOSE:
                    user32.DestroyWindow(hwnd)
                    return 0
                elif msg == _WM_DESTROY:
                    user32.PostQuitMessage(0)
                    return 0
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            wnd_proc_ref = WNDPROC(_wnd_proc)
            hinstance = kernel32.GetModuleHandleW(None)
            cls_name = f"BujjiPowerMonitor_{threading.get_ident()}"

            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = wnd_proc_ref
            wc.hInstance = hinstance
            wc.lpszClassName = cls_name

            atom = user32.RegisterClassExW(ctypes.byref(wc))
            if not atom:
                logger.debug("[PowerMonitor] RegisterClassExW returned 0")
                return

            hwnd_msg = wintypes.HWND(-3)  # HWND_MESSAGE
            hwnd = user32.CreateWindowExW(
                0, cls_name, cls_name, 0, 0, 0, 0, 0, hwnd_msg, None, hinstance, None
            )
            if not hwnd:
                user32.UnregisterClassW(cls_name, hinstance)
                return

            self._hwnd = hwnd
            power_handle = user32.RegisterPowerSettingNotification(hwnd, ctypes.byref(guid_display), 0)
            wts_ok = False
            try:
                wts_ok = bool(wtsapi32.WTSRegisterSessionNotification(hwnd, _NOTIFY_FOR_THIS_SESSION))
            except Exception:
                pass

            logger.info("[PowerMonitor] Active (Modern Standby / Sleep / Unlock watcher ready).")

            msg = wintypes.MSG()
            while not self._stop_event.is_set():
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))

            try:
                if power_handle:
                    user32.UnregisterPowerSettingNotification(power_handle)
            except Exception:
                pass
            try:
                if wts_ok:
                    wtsapi32.WTSUnRegisterSessionNotification(hwnd)
            except Exception:
                pass
            try:
                user32.UnregisterClassW(cls_name, hinstance)
            except Exception:
                pass
            self._hwnd = None
        except Exception as exc:
            logger.debug("[PowerMonitor] Loop exited: %s", exc)
