"""
actions/device_index.py — Device-wide application index for Bujji OS Assistant.

Scans the local Windows device once (cached) and resolves any installed app by
natural language name. Used by app_launcher, music_player, and compound actions.

All discovery is local — PowerShell Get-StartApps, Start Menu shortcuts, PATH.
No cloud APIs, no paid services.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("bujji.actions.device_index")

_START_MENU_PATHS: List[Path] = [
    Path(r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs"),
    Path(os.environ.get("AppData", r"C:\Users\Default\AppData\Roaming"))
    / "Microsoft" / "Windows" / "Start Menu" / "Programs",
]

_EXE_SEARCH_PATHS: List[Path] = [
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
    Path(os.environ.get("LocalAppData", r"C:\Users\Default\AppData\Local")),
    Path(os.environ.get("AppData", r"C:\Users\Default\AppData\Roaming")),
]

# Music apps in preference order for PLAY_MUSIC fallback chain
MUSIC_APP_ALIASES: Dict[str, Tuple[str, str]] = {
    "spotify":           ("protocol", "spotify:"),
    "youtube music":     ("url",      "https://music.youtube.com/search?q={query}"),
    "groove":            ("protocol", "mswindowsmusic:"),
    "windows media player": ("exe",   "wmplayer.exe"),
    "vlc":               ("exe",      "vlc.exe"),
    "itunes":            ("exe",      "itunes.exe"),
    "apple music":       ("protocol", "itms:"),
}

# Static aliases shared with app_launcher (instant resolution)
KNOWN_APPS: Dict[str, Tuple[str, str]] = {
    "chrome":             ("exe",      "chrome.exe"),
    "google chrome":      ("exe",      "chrome.exe"),
    "edge":               ("exe",      "msedge.exe"),
    "microsoft edge":     ("exe",      "msedge.exe"),
    "firefox":            ("exe",      "firefox.exe"),
    "youtube":            ("url",      "https://www.youtube.com"),
    "whatsapp":           ("protocol", "whatsapp://"),
    "telegram":           ("protocol", "tg://"),
    "discord":            ("exe",      "discord.exe"),
    "spotify":            ("protocol", "spotify:"),
    "notepad":            ("exe",      "notepad.exe"),
    "calculator":         ("protocol", "ms-calculator:"),
    "camera":             ("protocol", "microsoft.windows.camera:"),
    "settings":           ("protocol", "ms-settings:"),
    "file explorer":      ("exe",      "explorer.exe"),
    "terminal":           ("exe",      "wt.exe"),
    "windows terminal":   ("exe",      "wt.exe"),
    "phone link":         ("protocol", "ms-phone:"),
    "your phone":         ("protocol", "ms-phone:"),
    "phone":              ("protocol", "ms-phone:"),
}

_start_apps_cache: Optional[List[Dict[str, str]]] = None
_start_apps_lock = threading.Lock()
_start_apps_ts = 0.0
_CACHE_TTL = 300


def normalize(name: str) -> str:
    n = name.lower()
    n = re.sub(r"[^\w\s]", " ", n)
    n = re.sub(r"\s+", " ", n).strip()
    return n


def similarity_score(query_norm: str, candidate_norm: str) -> float:
    if query_norm == candidate_norm:
        return 1.0
    if query_norm in candidate_norm:
        return 0.9
    if candidate_norm in query_norm:
        return 0.85
    qw = set(query_norm.split())
    cw = set(candidate_norm.split())
    if not qw:
        return 0.0
    return len(qw & cw) / max(len(qw), len(cw))


def get_installed_apps(force_refresh: bool = False) -> List[Dict[str, str]]:
    """Return [{Name, AppID}, ...] from Windows Get-StartApps (cached 5 min)."""
    global _start_apps_cache, _start_apps_ts
    with _start_apps_lock:
        if (
            not force_refresh
            and _start_apps_cache is not None
            and (time.time() - _start_apps_ts) < _CACHE_TTL
        ):
            return _start_apps_cache
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 "Get-StartApps | ConvertTo-Json -Depth 2"],
                capture_output=True, text=True, timeout=20,
            )
            if result.returncode == 0 and result.stdout.strip():
                raw = json.loads(result.stdout)
                if isinstance(raw, dict):
                    raw = [raw]
                _start_apps_cache = raw
                _start_apps_ts = time.time()
                logger.debug("DeviceIndex: cached %d installed apps", len(raw))
                return _start_apps_cache
        except Exception as e:
            logger.warning("DeviceIndex Get-StartApps failed: %s", e)
        _start_apps_cache = []
        _start_apps_ts = time.time()
        return []


def find_installed_app(app_name: str, min_score: float = 0.75) -> Optional[Dict[str, str]]:
    """Find best matching installed app by display name."""
    query_norm = normalize(app_name)
    best_score = 0.0
    best_app: Optional[Dict[str, str]] = None
    for app in get_installed_apps():
        name = app.get("Name", "")
        score = similarity_score(query_norm, normalize(name))
        if score > best_score:
            best_score = score
            best_app = app
    if best_score >= min_score and best_app:
        return best_app
    return None


def find_known_alias(app_name: str) -> Optional[Tuple[str, str]]:
    """Return (resolve_type, target) from static alias dict, or None."""
    normalized = normalize(app_name)
    if normalized in KNOWN_APPS:
        return KNOWN_APPS[normalized]
    best_score = 0.0
    best: Optional[Tuple[str, str]] = None
    for alias, pair in KNOWN_APPS.items():
        score = similarity_score(normalized, alias)
        if score > best_score:
            best_score = score
            best = pair
    if best_score >= 0.75 and best:
        return best
    return None


def find_music_app(preferred: Optional[str] = None) -> Optional[Tuple[str, str, str]]:
    """
    Return (app_label, resolve_type, target) for the best available music app.
    Checks preferred name first, then fallback chain.
    """
    candidates: List[str] = []
    if preferred:
        candidates.append(preferred.lower().strip())
    candidates.extend(MUSIC_APP_ALIASES.keys())

    seen = set()
    for name in candidates:
        if name in seen:
            continue
        seen.add(name)
        if name in MUSIC_APP_ALIASES:
            rtype, target = MUSIC_APP_ALIASES[name]
            if rtype == "protocol":
                if _protocol_available(target):
                    return name, rtype, target
            elif rtype == "exe":
                if _exe_available(target):
                    return name, rtype, target
            else:
                return name, rtype, target
        installed = find_installed_app(name, min_score=0.8)
        if installed:
            return name, "appid", installed.get("AppID", "")
    return None


def list_matching_apps(query: str, limit: int = 5) -> List[str]:
    """Return display names of installed apps matching query (for diagnostics)."""
    q = normalize(query)
    scored: List[Tuple[float, str]] = []
    for app in get_installed_apps():
        name = app.get("Name", "")
        score = similarity_score(q, normalize(name))
        if score >= 0.5:
            scored.append((score, name))
    scored.sort(key=lambda x: -x[0])
    return [n for _, n in scored[:limit]]


def _protocol_available(protocol: str) -> bool:
    """True only if the handler app is actually installed (not just aliased)."""
    if protocol.startswith("spotify"):
        return _spotify_installed()
    if protocol.startswith("mswindowsmusic"):
        return find_installed_app("groove music", min_score=0.7) is not None
    if protocol.startswith("itms"):
        return _exe_quick("itunes.exe") is not None
    return True


def _spotify_installed() -> bool:
    candidates = [
        Path(os.environ.get("APPDATA", "")) / "Spotify" / "Spotify.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WindowsApps" / "Spotify.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Spotify" / "Spotify.exe",
    ]
    if any(p.is_file() for p in candidates):
        return True
    return find_installed_app("spotify", min_score=0.8) is not None


def _exe_quick(exe_name: str) -> Optional[Path]:
    """Check PATH and well-known folders — never recursive-scan Program Files."""
    import shutil
    found = shutil.which(exe_name)
    if found:
        return Path(found)
    known = {
        "vlc.exe": [
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "VideoLAN" / "VLC" / "vlc.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "VideoLAN" / "VLC" / "vlc.exe",
        ],
        "wmplayer.exe": [
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Windows Media Player" / "wmplayer.exe",
        ],
        "itunes.exe": [
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "iTunes" / "iTunes.exe",
        ],
        "spotify.exe": [
            Path(os.environ.get("APPDATA", "")) / "Spotify" / "Spotify.exe",
        ],
    }
    for p in known.get(exe_name.lower(), []):
        if p.is_file():
            return p
    return None


def _exe_available(exe_name: str) -> bool:
    return _exe_quick(exe_name) is not None
