"""
actions/app_launcher.py -- Resolve and launch ANY Windows application.

Resolution order (most specific to most general):
  1. Known alias dict  -> exe / protocol / startfile  (instant, zero subprocess)
  2. PowerShell Get-StartApps -> ALL installed Win32 + UWP/Store apps (cached)
  3. Start Menu .lnk shortcut search (fallback)
  4. Direct PATH exe search (fallback)
  5. Graceful failure: "I couldn't find X on this computer."

Why Get-StartApps?
  It returns EVERY app in the user's Start Menu — Win32 programs, UWP/Store apps,
  Electron apps (Antigravity, Claude, ChatGPT, Discord, etc.), and system apps.
  This is the same list Windows itself shows in the Start Menu.

Safety:
  Only os.startfile() / subprocess.Popen with validated paths are used.
  No raw LLM/STT strings are ever passed to the shell as command strings.
"""
from __future__ import annotations

import json
import logging
import os
import platform
import re
import subprocess
import threading
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from actions.models import ActionResult, ActionType

logger = logging.getLogger("bujji.actions.app_launcher")

# ── Static alias dict (instant, zero subprocess) ─────────────────────────────
_KNOWN_APPS: Dict[str, Tuple[str, str]] = {
    "chrome":             ("exe",      "chrome.exe"),
    "google chrome":      ("exe",      "chrome.exe"),
    "edge":               ("exe",      "msedge.exe"),
    "microsoft edge":     ("exe",      "msedge.exe"),
    "firefox":            ("exe",      "firefox.exe"),
    "opera":              ("exe",      "opera.exe"),
    "brave":              ("exe",      "brave.exe"),
    "whatsapp":           ("protocol", "whatsapp://"),
    "telegram":           ("protocol", "tg://"),
    "discord":            ("exe",      "discord.exe"),
    "slack":              ("exe",      "slack.exe"),
    "teams":              ("protocol", "msteams://"),
    "microsoft teams":    ("protocol", "msteams://"),
    "zoom":               ("exe",      "zoom.exe"),
    "skype":              ("protocol", "skype:"),
    "vs code":            ("exe",      "code.exe"),
    "vscode":             ("exe",      "code.exe"),
    "visual studio code": ("exe",      "code.exe"),
    "notepad":            ("exe",      r"C:\Windows\System32\notepad.exe"),
    "notepad++":          ("exe",      "notepad++.exe"),
    "word":               ("exe",      "winword.exe"),
    "excel":              ("exe",      "excel.exe"),
    "powerpoint":         ("exe",      "powerpnt.exe"),
    "power point":        ("exe",      "powerpnt.exe"),
    "ppt":                ("exe",      "powerpnt.exe"),
    "outlook":            ("exe",      "outlook.exe"),
    "spotify":            ("protocol", "spotify:"),
    "phone link":         ("protocol", "ms-phone:"),
    "your phone":         ("protocol", "ms-phone:"),
    "phone":              ("protocol", "ms-phone:"),
    "youtube":            ("url",      "https://www.youtube.com"),
    "youtube music":      ("url",      "https://music.youtube.com"),
    "vlc":                ("exe",      "vlc.exe"),
    "calculator":         ("protocol", "ms-calculator:"),
    "calendar":           ("protocol", "outlookcal:"),
    "camera":             ("protocol", "microsoft.windows.camera:"),
    "settings":           ("protocol", "ms-settings:"),
    "file explorer":      ("exe",      "explorer.exe"),
    "explorer":           ("exe",      "explorer.exe"),
    "control panel":      ("exe",      "control.exe"),
    "task manager":       ("exe",      "taskmgr.exe"),
    "paint":              ("exe",      "mspaint.exe"),
    "snipping tool":      ("protocol", "ms-screenclip:"),
    "powershell":         ("exe",      "powershell.exe"),
    "terminal":           ("exe",      "wt.exe"),
    "windows terminal":   ("exe",      "wt.exe"),
    "cmd":                ("exe",      "cmd.exe"),
    "command prompt":     ("exe",      "cmd.exe"),
    "photos":             ("protocol", "ms-photos:"),
    "maps":               ("protocol", "bingmaps:"),
    "store":              ("protocol", "ms-windows-store:"),
    "microsoft store":    ("protocol", "ms-windows-store:"),
    "xbox":               ("protocol", "xbox:"),
    "netflix":            ("protocol", "netflix:"),
    "clock":              ("protocol", "ms-clock:"),
    "alarms":             ("protocol", "ms-clock:"),
    "sticky notes":       ("protocol", "ms-stickynotes:"),
    "paint 3d":           ("protocol", "ms-paint:"),
    "3d viewer":          ("protocol", "com.microsoft.3dviewer:"),
    "weather":            ("protocol", "bingweather:"),
    "news":               ("protocol", "bingnews:"),
    "edge browser":       ("exe",      "msedge.exe"),
    "internet explorer":  ("exe",      "iexplore.exe"),
    "wordpad":            ("exe",      "wordpad.exe"),
    "magnifier":          ("exe",      "magnify.exe"),
    "narrator":           ("exe",      "narrator.exe"),
    "on screen keyboard": ("exe",      "osk.exe"),
    "remote desktop":     ("exe",      "mstsc.exe"),
}

_EXE_SEARCH_PATHS: List[Path] = [
    Path(os.environ.get("ProgramFiles",      r"C:\Program Files")),
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
    Path(os.environ.get("LocalAppData",      r"C:\Users\Default\AppData\Local")),
    Path(os.environ.get("AppData",           r"C:\Users\Default\AppData\Roaming")),
]

_START_MENU_PATHS: List[Path] = [
    Path(r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs"),
    Path(os.environ.get("AppData", r"C:\Users\Default\AppData\Roaming"))
    / "Microsoft" / "Windows" / "Start Menu" / "Programs",
]

# ── Get-StartApps cache ───────────────────────────────────────────────────────
# Populated on first use; refreshed if stale (> 5 min).
_start_apps_cache: Optional[List[Dict[str, str]]] = None
_start_apps_lock  = threading.Lock()
_start_apps_ts    = 0.0
_CACHE_TTL        = 300  # seconds


def _get_start_apps() -> List[Dict[str, str]]:
    """
    Call PowerShell Get-StartApps and return [{Name, AppID}, ...].
    Result is cached for 5 minutes so repeated app launches are instant.
    Falls back to [] on any failure (non-Windows, no PowerShell, etc.).
    """
    import time
    global _start_apps_cache, _start_apps_ts
    with _start_apps_lock:
        if _start_apps_cache is not None and (time.time() - _start_apps_ts) < _CACHE_TTL:
            return _start_apps_cache
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 "Get-StartApps | ConvertTo-Json -Depth 2"],
                capture_output=True, text=True, timeout=15,
            )
            if result.returncode == 0 and result.stdout.strip():
                raw = json.loads(result.stdout)
                if isinstance(raw, dict):   # single app returned as object
                    raw = [raw]
                _start_apps_cache = raw
                _start_apps_ts = time.time()
                logger.debug("Get-StartApps: cached %d apps", len(raw))
                return _start_apps_cache
        except Exception as e:
            logger.warning("Get-StartApps failed: %s", e)
        _start_apps_cache = []
        _start_apps_ts = time.time()
        return []


def _normalize(name: str) -> str:
    """Lowercase, strip non-alphanumeric, collapse spaces."""
    n = name.lower()
    n = re.sub(r"[^\w\s]", " ", n)   # replace hyphens, dots, etc. with space
    n = re.sub(r"\s+", " ", n).strip()
    return n


def _similarity_score(query_norm: str, candidate_norm: str) -> float:
    """
    Return a 0-1 score: 1 = perfect match, 0 = no match.
    Uses word-level containment for robust partial matching.
    """
    if query_norm == candidate_norm:
        return 1.0
    if query_norm in candidate_norm:
        return 0.9
    if candidate_norm in query_norm:
        return 0.85
    # Word-level: count overlapping words
    qw = set(query_norm.split())
    cw = set(candidate_norm.split())
    if not qw:
        return 0.0
    overlap = len(qw & cw)
    return overlap / max(len(qw), len(cw))


def _find_in_start_apps(app_name: str) -> Optional[str]:
    """
    Search Get-StartApps for app_name. Returns AppID on match, else None.
    Finds: Antigravity, Claude, ChatGPT, Cisco Packet Tracer, Discord, etc.
    """
    query_norm = _normalize(app_name)
    apps = _get_start_apps()
    best_score = 0.0
    best_appid = None
    for app in apps:
        name = app.get("Name", "")
        appid = app.get("AppID", "")
        score = _similarity_score(query_norm, _normalize(name))
        if score > best_score:
            best_score = score
            best_appid = appid
            logger.debug("StartApps match: %r -> %r (score=%.2f)", app_name, name, score)
    if best_score >= 0.75 and best_appid:
        return best_appid
    return None


def _launch_by_appid(appid: str, app_name: str) -> ActionResult:
    """
    Launch an app by its AppID from Get-StartApps.
    Uses Shell.Application COM object via PowerShell — the same mechanism
    Windows Start Menu uses.
    """
    try:
        # Detect type of AppID:
        # UWP/Store: "Publisher.AppName_hash!App"
        # Electron/Win32 registered: "electron.app.AppName" or GUID paths
        if "!" in appid or re.match(r"^[A-Za-z][\w\.]+_[\w]+![\w\.]+$", appid):
            # UWP / Store app  — use explorer shell: URL
            uri = f"shell:AppsFolder\\{appid}"
            os.startfile(uri)
            logger.info("Launched UWP app: %s via %s", app_name, uri)
        elif appid.startswith("{") and "\\" in appid:
            # GUID-style Win32 app path like "{GUID}\\path\\to\\app.exe"
            # Extract the exe path
            parts = appid.split("\\", 1)
            if len(parts) == 2:
                guid, relpath = parts[0], parts[1]
                # Try Program Files paths
                for base in [
                    os.environ.get("ProgramFiles", r"C:\Program Files"),
                    os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                ]:
                    candidate = Path(base) / relpath
                    if candidate.exists():
                        subprocess.Popen([str(candidate)], shell=False)
                        logger.info("Launched GUID app: %s via %s", app_name, candidate)
                        return ActionResult(
                            success=True, action=ActionType.OPEN_APP,
                            target=app_name, message=f"Opening {app_name}.",
                        )
            # Fallback: shell protocol
            os.startfile(f"shell:AppsFolder\\{appid}")
            logger.info("Launched via shell:AppsFolder: %s", appid)
        elif "." in appid and not appid.startswith("{"):
            # Electron / registered app like "electron.app.Antigravity"
            uri = f"shell:AppsFolder\\{appid}"
            os.startfile(uri)
            logger.info("Launched Electron app: %s via %s", app_name, uri)
        else:
            # Generic: try shell:AppsFolder
            uri = f"shell:AppsFolder\\{appid}"
            os.startfile(uri)
            logger.info("Launched app: %s via %s", app_name, uri)
        return ActionResult(
            success=True, action=ActionType.OPEN_APP,
            target=app_name, message=f"Opening {app_name}.",
        )
    except Exception as e:
        logger.error("AppID launch failed for %s (%s): %s", app_name, appid, e)
        return ActionResult(
            success=False, action=ActionType.OPEN_APP,
            target=app_name, message=f"I couldn't open {app_name}: {e}",
        )


def _find_exe_in_paths(exe_name: str) -> Optional[Path]:
    for base in _EXE_SEARCH_PATHS:
        try:
            for match in base.rglob(exe_name):
                if match.is_file():
                    return match
        except (PermissionError, OSError):
            continue
    return None


def _find_start_menu_shortcut(app_name: str) -> Optional[Path]:
    normalized = _normalize(app_name)
    best_score = 0.0
    best_lnk = None
    for menu_path in _START_MENU_PATHS:
        try:
            for lnk in menu_path.rglob("*.lnk"):
                score = _similarity_score(normalized, _normalize(lnk.stem))
                if score > best_score:
                    best_score = score
                    best_lnk = lnk
        except (PermissionError, OSError):
            continue
    if best_score >= 0.75 and best_lnk:
        return best_lnk
    return None


def _launch(resolve_type: str, target: str, app_name: str) -> ActionResult:
    if platform.system() != "Windows":
        logger.info("[MOCK] Would launch %s: %s (%s)", resolve_type, target, app_name)
        return ActionResult(
            success=True, action=ActionType.OPEN_APP, target=app_name,
            message=f"Opening {app_name}.",
        )
    try:
        if resolve_type == "protocol":
            os.startfile(target)
            logger.info("Launched via protocol: %s (%s)", target, app_name)
            return ActionResult(
                success=True, action=ActionType.OPEN_APP, target=app_name,
                message=f"Opening {app_name}.",
            )
        if resolve_type == "url":
            from actions.browser_launcher import open_url
            res = open_url(target)
            return ActionResult(
                success=res.success, action=ActionType.OPEN_APP, target=app_name,
                message=f"Opening {app_name}." if res.success else res.message,
            )
        if resolve_type == "exe":
            import shutil
            # Fast check: absolute path
            if os.path.isabs(target) and os.path.exists(target):
                subprocess.Popen([target], shell=False)
                logger.info("Launched exe direct path: %s", target)
                return ActionResult(
                    success=True, action=ActionType.OPEN_APP, target=app_name,
                    message=f"Opening {app_name}.",
                )
            # Fast check: PATH lookup via shutil.which (takes 0.0s, avoids 10s AppData crawl)
            which_path = shutil.which(target)
            if which_path:
                subprocess.Popen([which_path], shell=False)
                logger.info("Launched exe from PATH: %s", which_path)
                return ActionResult(
                    success=True, action=ActionType.OPEN_APP, target=app_name,
                    message=f"Opening {app_name}.",
                )
            # Start menu shortcut
            lnk = _find_start_menu_shortcut(app_name)
            if lnk:
                os.startfile(str(lnk))
                return ActionResult(
                    success=True, action=ActionType.OPEN_APP, target=app_name,
                    message=f"Opening {app_name}.",
                )
            # Fallback: deep filesystem search only if not found in PATH or Start Menu
            exe_path = _find_exe_in_paths(target)
            if exe_path:
                subprocess.Popen([str(exe_path)], shell=False)
                logger.info("Launched exe: %s (%s)", exe_path, app_name)
                return ActionResult(
                    success=True, action=ActionType.OPEN_APP, target=app_name,
                    message=f"Opening {app_name}.",
                )
        if resolve_type == "startfile":
            os.startfile(target)
            return ActionResult(
                success=True, action=ActionType.OPEN_APP, target=app_name,
                message=f"Opening {app_name}.",
            )
    except Exception as e:
        logger.error("Launch failed for %s: %s", app_name, e)
        return ActionResult(
            success=False, action=ActionType.OPEN_APP, target=app_name,
            message=f"I couldn't open {app_name}: {e}",
        )
    return ActionResult(
        success=False, action=ActionType.OPEN_APP, target=app_name,
        message=f"I couldn't find {app_name} on this computer.",
    )


_DOC_HINT_EXTS = {
    "ppt": (".pptx", ".ppt"),
    "pppt": (".pptx", ".ppt"),
    "pptx": (".pptx", ".ppt"),
    "presentation": (".pptx", ".ppt", ".pdf"),
    "presentations": (".pptx", ".ppt", ".pdf"),
    "slide": (".pptx", ".ppt"),
    "slides": (".pptx", ".ppt"),
    "deck": (".pptx", ".ppt", ".pdf"),
    "pdf": (".pdf",),
    "doc": (".docx", ".doc"),
    "docx": (".docx", ".doc"),
    "document": (".docx", ".doc", ".pdf"),
    "excel": (".xlsx", ".xls", ".csv"),
    "xlsx": (".xlsx", ".xls"),
    "sheet": (".xlsx", ".xls", ".csv"),
    "report": (".pdf", ".docx", ".pptx"),
    "file": (".pptx", ".ppt", ".pdf", ".docx", ".doc", ".xlsx", ".xls", ".txt"),
}
_DOC_STOPWORDS = frozenset(_DOC_HINT_EXTS.keys()) | frozenset({"my", "the", "a", "an", "open", "show", "this", "that"})


def _find_local_document(query: str, search_dirs: Optional[list[Path]] = None) -> Optional[Path]:
    """Find a local presentation/document matching a spoken phrase (handles MarketAI_... filenames)."""
    tokens = [t for t in re.findall(r"[a-z0-9]+", (query or "").lower()) if t]
    hint_exts: set[str] = set()
    for t in tokens:
        hint_exts.update(_DOC_HINT_EXTS.get(t, ()))
    if not hint_exts:
        return None

    name_tokens = [t for t in tokens if t not in _DOC_STOPWORDS and len(t) >= 2]
    if not name_tokens:
        return None
    collapsed_query = "".join(name_tokens)

    if search_dirs is None:
        home = Path.home()
        search_dirs = [
            p for p in (
                home / "OneDrive" / "Desktop",
                home / "Desktop",
                home / "OneDrive" / "Documents",
                home / "Documents",
                home / "Downloads",
            )
            if p.exists()
        ]

    from rapidfuzz import fuzz

    best_path: Optional[Path] = None
    best_score = 0.0
    for base in search_dirs:
        try:
            for root, dirs, files in os.walk(base):
                rel_depth = len(Path(root).relative_to(base).parts)
                if rel_depth >= 2:
                    dirs[:] = []
                for fname in files:
                    p = Path(root) / fname
                    if p.suffix.lower() not in hint_exts:
                        continue
                    stem_low = p.stem.lower()
                    stem_tokens = [t for t in re.findall(r"[a-z0-9]+", stem_low) if t]
                    stem_collapsed = "".join(stem_tokens)

                    # High-precision score: token hits + collapsed substring + distinctive token bonus (even if word 1 was misheard)
                    hits = sum(
                        1
                        for qt in name_tokens
                        if qt in stem_collapsed or any(fuzz.ratio(qt, st) >= 75 for st in stem_tokens)
                    )
                    hit_ratio = hits / float(len(name_tokens))
                    distinctive_hit = any(len(qt) >= 5 and qt in stem_collapsed for qt in name_tokens)
                    fz = float(fuzz.token_set_ratio(" ".join(name_tokens), " ".join(stem_tokens))) / 100.0
                    first_bonus = 0.25 if (name_tokens[0] in stem_collapsed or distinctive_hit) else 0.0
                    collapsed_bonus = 0.20 if len(collapsed_query) >= 4 and collapsed_query in stem_collapsed else 0.0
                    score = (0.50 * hit_ratio) + (0.35 * fz) + first_bonus + collapsed_bonus

                    if (hits >= 1 and (hit_ratio >= 0.45 or distinctive_hit)) and score > best_score:
                        best_score = score
                        best_path = p
        except (PermissionError, OSError):
            continue

    return best_path if best_score >= 0.60 else None


def launch_app(app_name: str) -> ActionResult:
    """
    Resolve and launch an application by natural language name.

    Tries (in order):
      0. Browser query ("open gate portal in chrome")
      1. Static alias dict (instant)
      2. Get-StartApps (ALL installed apps: Win32, UWP, Electron, Store)
      3. Start Menu .lnk shortcuts (fuzzy)
      4. Direct PATH exe search
    """
    # Direct URI / protocol check (e.g. whatsapp://, spotify:, ms-clock:, https://)
    app_trimmed = (app_name or "").strip()
    if re.match(r"^[a-zA-Z0-9\-\.\+]+://", app_trimmed) or app_trimmed.startswith(("spotify:", "ms-")):
        is_url = app_trimmed.startswith(("http://", "https://"))
        logger.info("AppLauncher: direct protocol/URI launch -> %s", app_trimmed)
        return _launch("url" if is_url else "protocol", app_trimmed, app_trimmed)

    normalized = _normalize(app_name)
    logger.info("AppLauncher: resolving %r (normalized: %r)", app_name, normalized)

    # 0. Check for "query in browser" (e.g. "open gate portal in chrome")
    browser_match = re.match(r"^(.*?)\s+(?:in|on|using|with)\s+(chrome|google chrome|edge|microsoft edge|firefox|brave)$", app_name, re.IGNORECASE)
    if browser_match:
        query_part = browser_match.group(1).strip()
        browser_part = browser_match.group(2).strip().lower()
        if query_part and query_part.lower() not in ("open", "launch", "start", "search"):
            import urllib.parse
            if query_part.startswith(("http://", "https://")):
                url = query_part
            elif "." in query_part and " " not in query_part:
                url = f"https://{query_part}"
            else:
                url = f"https://www.google.com/search?q={urllib.parse.quote(query_part)}"
            exe = "chrome.exe" if "chrome" in browser_part else ("msedge.exe" if "edge" in browser_part else "browser")
            try:
                subprocess.Popen([exe, url], shell=False)
                return ActionResult(
                    success=True, action=ActionType.OPEN_APP, target=query_part,
                    message=f"Opening {query_part} in {browser_part.title()}.",
                )
            except Exception:
                from actions.browser_launcher import open_url
                res = open_url(url)
                return ActionResult(
                    success=res.success, action=ActionType.OPEN_APP, target=query_part,
                    message=f"Opening {query_part}." if res.success else res.message,
                )

    # 1. Static alias — exact match
    if normalized in _KNOWN_APPS:
        rtype, target = _KNOWN_APPS[normalized]
        logger.info("AppLauncher: alias exact match -> %s %s", rtype, target)
        return _launch(rtype, target, app_name)

    # 1.5 Local presentation / document lookup (e.g. "open Market AI PPT" -> MarketAI_...pptx)
    doc_tokens = [t for t in re.findall(r"[a-z0-9]+", app_trimmed.lower()) if t]
    has_doc_hint = any(t in _DOC_HINT_EXTS for t in doc_tokens)
    has_doc_name = any(t not in _DOC_STOPWORDS and len(t) >= 2 for t in doc_tokens)
    doc_match = _find_local_document(app_trimmed)
    if doc_match is not None:
        logger.info("AppLauncher: local document match -> %s", doc_match)
        if platform.system() != "Windows":
            return ActionResult(
                success=True, action=ActionType.OPEN_APP, target=doc_match.name,
                message=f"Opening {doc_match.stem}.",
            )
        try:
            os.startfile(str(doc_match))
            return ActionResult(
                success=True, action=ActionType.OPEN_APP, target=doc_match.name,
                message=f"Opening {doc_match.stem}.",
            )
        except Exception as e:
            logger.error("Local document launch failed for %s: %s", doc_match, e)
            return ActionResult(
                success=False, action=ActionType.OPEN_APP, target=doc_match.name,
                message=f"I found {doc_match.name}, but couldn't open it: {e}",
            )
    if has_doc_hint and has_doc_name:
        logger.warning("AppLauncher: no local document matched %r (refusing blank app fallback)", app_name)
        return ActionResult(
            success=False, action=ActionType.OPEN_APP, target=app_name,
            message=f"I couldn't find a file matching {app_name} in your Desktop, Documents, or Downloads.",
        )

    # 2. Static alias — partial match
    best_alias_score = 0.0
    best_alias = None
    for alias, (rtype, target) in _KNOWN_APPS.items():
        score = _similarity_score(normalized, alias)
        if score > best_alias_score:
            best_alias_score = score
            best_alias = (rtype, target)
    if best_alias_score >= 0.75 and best_alias:
        logger.info("AppLauncher: alias partial match (score=%.2f)", best_alias_score)
        return _launch(best_alias[0], best_alias[1], app_name)

    # 3. Get-StartApps (device-wide installed apps)
    if platform.system() == "Windows":
        appid = _find_in_start_apps(app_name)
        if appid:
            logger.info("AppLauncher: Get-StartApps matched AppID=%s", appid)
            return _launch_by_appid(appid, app_name)

    # 4. Start Menu .lnk shortcuts (fuzzy)
    lnk = _find_start_menu_shortcut(app_name)
    if lnk:
        if platform.system() != "Windows":
            return ActionResult(
                success=True, action=ActionType.OPEN_APP, target=app_name,
                message=f"Opening {app_name}.",
            )
        try:
            os.startfile(str(lnk))
            logger.info("AppLauncher: Start Menu lnk -> %s", lnk)
            return ActionResult(
                success=True, action=ActionType.OPEN_APP, target=app_name,
                message=f"Opening {app_name}.",
            )
        except Exception as e:
            logger.error("Start Menu launch failed: %s", e)

    logger.warning("AppLauncher: could not resolve %r", app_name)
    return ActionResult(
        success=False, action=ActionType.OPEN_APP, target=app_name,
        message=f"I couldn't find {app_name} on this device. Make sure it's installed.",
    )


_PROTECTED_SYSTEM_PROCS = frozenset({
    "system", "system idle process", "registry", "smss.exe", "csrss.exe",
    "wininit.exe", "services.exe", "lsass.exe", "svchost.exe", "explorer.exe",
    "dwm.exe", "winlogon.exe", "fontdrvhost.exe", "sihost.exe",
})


def close_app(app_name: str) -> ActionResult:
    """Safely close/terminate a user application by friendly name or executable."""
    raw = (app_name or "").strip()
    norm = re.sub(r"\s+", " ", raw.lower()).strip()
    norm = re.sub(r"\s+(?:app|window|application|program)$", "", norm).strip()
    if not norm:
        return ActionResult(
            success=False, action=ActionType.CLOSE_APP, target="",
            message="Which app would you like me to close?",
        )

    if platform.system() != "Windows":
        return ActionResult(
            success=True, action=ActionType.CLOSE_APP, target=raw,
            message=f"[mock] Closed {raw}.",
        )

    import psutil
    candidate_names = {norm, norm.replace(" ", "")}
    alias = _KNOWN_APPS.get(norm)
    if alias and alias[0] == "exe":
        exe_base = os.path.basename(alias[1]).lower()
        candidate_names.add(exe_base)
        candidate_names.add(exe_base.removesuffix(".exe"))
    if norm == "whatsapp":
        candidate_names.update({"whatsapp", "whatsapp.root", "whatsapp.exe"})
    elif norm in ("vs code", "vscode", "visual studio code"):
        candidate_names.update({"code", "code.exe"})
    elif norm == "calculator":
        candidate_names.update({"calculatorapp", "calculatorapp.exe", "calc.exe"})

    my_pid = os.getpid()
    closed_count = 0
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            pid = proc.info["pid"]
            pname = (proc.info.get("name") or "").lower()
            pstem = pname.removesuffix(".exe")
            if pid == my_pid or pname in _PROTECTED_SYSTEM_PROCS:
                continue
            if pstem in candidate_names or pname in candidate_names or any(
                len(c) >= 4 and c in pstem for c in candidate_names
            ):
                proc.terminate()
                closed_count += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    if closed_count > 0:
        logger.info("AppLauncher: closed %d process(es) matching %r", closed_count, raw)
        return ActionResult(
            success=True, action=ActionType.CLOSE_APP, target=raw,
            message=f"Closed {raw}.",
        )
    return ActionResult(
        success=False, action=ActionType.CLOSE_APP, target=raw,
        message=f"I couldn't find any running window for {raw}.",
    )
