"""
paths.py — Single source of truth for Bujji filesystem locations.

All paths are derived from this file's location (the active backend),
never from a hardcoded D:\\Bujji_AI install. Override with env vars.
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

logger = logging.getLogger("bujji.paths")

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent

_LEGACY_HINT = Path(r"D:\Bujji_AI")


def _is_foreign_legacy(path: Path) -> bool:
    """True if path is the other install (D:\\Bujji_AI) and we are not that install."""
    try:
        resolved = path.expanduser().resolve()
    except Exception:
        resolved = path
    legacy = str(_LEGACY_HINT.resolve()) if _LEGACY_HINT.exists() else str(_LEGACY_HINT)
    active = str(PROJECT_ROOT.resolve())
    rs, lg, ac = str(resolved).lower(), legacy.lower(), active.lower()
    if ac == lg:
        return False
    return rs == lg or rs.startswith(lg + os.sep) or rs.startswith(lg + "\\")


def _env_path(name: str, default: Path) -> Path:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    candidate = Path(raw).expanduser()
    if _is_foreign_legacy(candidate):
        logger.warning("Ignoring %s=%s (points at legacy D:\\Bujji_AI; using %s)",
                       name, raw, default)
        return default
    return candidate


# Models / voice samples / caches (large assets)
DATA_DIR = _env_path("BUJJI_DATA_DIR", PROJECT_ROOT / "Bujji")

# SQLite + Chroma application data
APP_DATA_DIR = _env_path("BUJJI_APP_DATA_DIR", PROJECT_ROOT / "data")

MEMORY_DB = _env_path("BUJJI_DB_PATH", APP_DATA_DIR / "bujji_memory.db")
if os.environ.get("BUJJI_MEMORY_DB"):
    MEMORY_DB = Path(os.environ["BUJJI_MEMORY_DB"]).expanduser()

CONTACTS_DB = _env_path("BUJJI_CONTACTS_DB_PATH", APP_DATA_DIR / "contacts.db")

CHROMA_DIR = _env_path("BUJJI_CHROMA_DIR", APP_DATA_DIR / "chroma")

VOICE_SAMPLE = _env_path(
    "BUJJI_VOICE_SAMPLE",
    DATA_DIR / "voice_samples" / "reference.wav",
)

MODELS_DIR = DATA_DIR / "models"
CACHE_DIR = DATA_DIR / "cache"
LOGS_DIR = DATA_DIR / "logs"

# Per-user local directory outside repository for browser automation, quarantine, and discovery
LOCAL_APP_DATA = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "Bujji"

BROWSER_PROFILE_DIR = _env_path("BUJJI_BROWSER_PROFILE_DIR", LOCAL_APP_DATA / "browser_profile")
QUARANTINE_DIR = _env_path("BUJJI_QUARANTINE_DIR", LOCAL_APP_DATA / "quarantine")
DISCOVERY_OUTPUT_DIR = _env_path("BUJJI_DISCOVERY_OUTPUT_DIR", LOCAL_APP_DATA / "discovery_output")


def is_inside_repo(path: Path | str) -> bool:
    """True if path resolves inside the active repository root (security assertion)."""
    try:
        p = Path(path).resolve()
        root = PROJECT_ROOT.resolve()
        return p == root or root in p.parents
    except Exception:
        return False


def ensure_dirs() -> None:
    for d in (DATA_DIR, APP_DATA_DIR, MODELS_DIR, CACHE_DIR, LOGS_DIR, CHROMA_DIR,
              DATA_DIR / "voice_samples", DATA_DIR / "temp",
              BROWSER_PROFILE_DIR, QUARANTINE_DIR, DISCOVERY_OUTPUT_DIR):
        d.mkdir(parents=True, exist_ok=True)


def scrub_legacy_sys_path() -> list[str]:
    """
    Keep the active backend first. Drop D:\\Bujji_AI application dirs from sys.path
    so those packages cannot shadow this install. Keep the active venv/site-packages
    even if the venv itself lives under D:\\Bujji_AI.
    """
    removed: list[str] = []
    legacy = str(_LEGACY_HINT).lower()
    active_root = str(PROJECT_ROOT.resolve()).lower()
    active_backend = str(BACKEND_DIR.resolve()).lower()
    if legacy == active_root:
        return removed
    kept = [str(BACKEND_DIR)]
    seen = {str(BACKEND_DIR).lower()}
    for p in sys.path:
        if not p:
            continue
        pl = p.replace("/", "\\").lower()
        if pl in seen:
            continue
        is_venv = "site-packages" in pl or "\\venv\\" in pl or "/venv/" in pl
        is_legacy_app = (
            (pl == legacy or pl.startswith(legacy + "\\") or pl.startswith(legacy + "/"))
            and active_root not in pl
            and not is_venv
        )
        if is_legacy_app:
            removed.append(p)
            continue
        kept.append(p)
        seen.add(pl)
    sys.path[:] = kept
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    elif sys.path[0] != str(BACKEND_DIR) and sys.path[0].lower() != active_backend:
        if str(BACKEND_DIR) in sys.path:
            sys.path.remove(str(BACKEND_DIR))
        sys.path.insert(0, str(BACKEND_DIR))
    return removed


def warn_if_legacy_contamination() -> list[str]:
    """Return remaining references to D:\\Bujji_AI that are not this project."""
    hits: list[str] = []
    legacy = str(_LEGACY_HINT).lower()
    active = str(PROJECT_ROOT.resolve()).lower()
    if legacy == active:
        return hits
    exe = sys.executable.replace("/", "\\").lower()
    if legacy in exe and active not in exe:
        hits.append(f"sys.executable: {sys.executable}  (activate {PROJECT_ROOT}\\backend\\venv when you create one)")
    for p in sys.path:
        pl = (p or "").replace("/", "\\").lower()
        if p and legacy in pl and active not in pl and "site-packages" not in pl and "\\venv\\" not in pl:
            hits.append(f"sys.path: {p}")
    for key in ("BUJJI_DATA_DIR", "BUJJI_DB_PATH", "BUJJI_MEMORY_DB", "BUJJI_VOICE_SAMPLE",
                "BUJJI_CHROMA_DIR", "PYTHONPATH"):
        val = os.environ.get(key, "")
        if val and legacy in val.replace("/", "\\").lower() and active not in val.replace("/", "\\").lower():
            hits.append(f"env {key}={val}")
    return hits


def log_resolved_paths() -> None:
    ensure_dirs()
    removed = scrub_legacy_sys_path()
    for p in removed:
        logger.warning("Removed legacy sys.path entry: %s", p)
    logger.info("Bujji paths | project=%s backend=%s python=%s", PROJECT_ROOT, BACKEND_DIR, sys.executable)
    logger.info("Bujji paths | data=%s app_data=%s db=%s chroma=%s voice=%s",
                DATA_DIR, APP_DATA_DIR, MEMORY_DB, CHROMA_DIR, VOICE_SAMPLE)
    hits = warn_if_legacy_contamination()
    for h in hits:
        logger.warning("Path contamination: %s", h)


def startup_banner_lines() -> list[str]:
    ensure_dirs()
    lines = [
        f"  Project  : {PROJECT_ROOT}",
        f"  Backend  : {BACKEND_DIR}",
        f"  Python   : {sys.executable}",
        f"  Data     : {DATA_DIR}",
        f"  Database : {MEMORY_DB}",
        f"  Chroma   : {CHROMA_DIR}",
        f"  Voice    : {VOICE_SAMPLE}",
    ]
    hits = warn_if_legacy_contamination()
    if hits:
        lines.append("  WARNING  : legacy D:\\Bujji_AI references detected:")
        lines.extend(f"           {h}" for h in hits)
    return lines
