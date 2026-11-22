"""
actions/media_controls.py — System media keys via Windows SendInput (free, local).

Controls any app that responds to standard media keys: Spotify, VLC, YouTube, etc.
"""
from __future__ import annotations

import logging
import platform
from enum import Enum

logger = logging.getLogger("bujji.actions.media_controls")


class MediaKey(Enum):
    PLAY_PAUSE = 0xB3
    NEXT       = 0xB0
    PREVIOUS   = 0xB1
    STOP       = 0xB4
    VOLUME_UP  = 0xAF
    VOLUME_DOWN = 0xAE
    MUTE       = 0xAD


def send_media_key(key: MediaKey) -> bool:
    """Send a virtual media key press on Windows. Returns True on success."""
    if platform.system() != "Windows":
        logger.info("[MOCK] Media key %s", key.name)
        return True
    try:
        import ctypes
        from ctypes import wintypes

        KEYEVENTF_EXTENDEDKEY = 0x0001
        KEYEVENTF_KEYUP       = 0x0002

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk",         wintypes.WORD),
                ("wScan",       wintypes.WORD),
                ("dwFlags",     wintypes.DWORD),
                ("time",        wintypes.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
            ]

        class INPUT(ctypes.Structure):
            class _I(ctypes.Union):
                _fields_ = [("ki", KEYBDINPUT)]
            _anonymous_ = ("i",)
            _fields_ = [("type", wintypes.DWORD), ("i", _I)]

        vk = key.value
        extra = ctypes.c_ulong(0)
        ii_  = INPUT._I()
        ii_.ki = KEYBDINPUT(vk, 0, KEYEVENTF_EXTENDEDKEY, 0, ctypes.pointer(extra))
        x    = INPUT(1, ii_)
        ctypes.windll.user32.SendInput(1, ctypes.byref(x), ctypes.sizeof(x))

        ii_.ki = KEYBDINPUT(vk, 0, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0, ctypes.pointer(extra))
        x      = INPUT(1, ii_)
        ctypes.windll.user32.SendInput(1, ctypes.byref(x), ctypes.sizeof(x))
        return True
    except Exception as e:
        logger.error("send_media_key failed: %s", e)
        return False
