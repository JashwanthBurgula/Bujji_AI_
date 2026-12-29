"""
tools/copilot_tool.py — Bujji Code Copilot Tool

Phase 1: Open project / file by voice via the VS Code CLI.
Phase 2: Analyse active code (Gemini + Ollama fallback) — wired in below.
Phase 3: Fix code with git checkpoint, verify, rollback.

Intent patterns handled here (matched by ToolRouter keyword pass):
  • "Bujji, open <project>"
  • "Bujji, open <project> in VS Code"
  • "Bujji, open file <path>"
  • "Bujji, open file <path> on line <N>"
  • "Bujji, analyse this code"      (Phase 2)
  • "Bujji, fix it"                 (Phase 3)
"""
from __future__ import annotations

import difflib
import json
import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Optional

logger = logging.getLogger("bujji.copilot")

# ─────────────────────────────────────────────────────────────────────────────
# Config: project map
# ─────────────────────────────────────────────────────────────────────────────
_CONFIG_FILE = Path(__file__).resolve().parents[2] / "config" / "copilot_projects.json"


def _load_projects() -> dict[str, str]:
    """Load project name → path mapping from config/copilot_projects.json."""
    try:
        with open(_CONFIG_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return {k.lower(): v for k, v in data.get("projects", {}).items()}
    except FileNotFoundError:
        logger.warning("[Copilot] copilot_projects.json not found at %s", _CONFIG_FILE)
        return {}
    except Exception as exc:
        logger.error("[Copilot] Failed loading project config: %s", exc)
        return {}


def _resolve_project(name: str) -> Optional[str]:
    """
    Resolve a spoken project name to an absolute path.
    1. Exact match (case-insensitive)
    2. Fuzzy match via difflib (cutoff 0.6)
    3. Raw filesystem path if it exists
    """
    projects = _load_projects()
    name_lc = name.strip().lower()

    # 1. Exact
    if name_lc in projects:
        return projects[name_lc]

    # 2. Fuzzy
    matches = difflib.get_close_matches(name_lc, projects.keys(), n=1, cutoff=0.6)
    if matches:
        matched_key = matches[0]
        logger.info("[Copilot] Fuzzy matched %r → %r", name, matched_key)
        return projects[matched_key]

    # 3. Raw path
    candidate = Path(name)
    if candidate.exists():
        return str(candidate)

    return None


# ─────────────────────────────────────────────────────────────────────────────
# VS Code launcher
# ─────────────────────────────────────────────────────────────────────────────
def _open_in_vscode(path: str, line: Optional[int] = None) -> bool:
    """
    Open path in VS Code via the `code` CLI.
    Returns True on success, False on error.
    """
    import shutil

    code_exe = shutil.which("code") or shutil.which("code.cmd")
    if not code_exe:
        logger.error("[Copilot] `code` CLI not found. Is VS Code installed with PATH entry?")
        return False

    args = [code_exe]
    if line is not None:
        # VS Code supports --goto file:line:col
        args += ["--goto", f"{path}:{line}:1"]
    else:
        args += [path]

    try:
        subprocess.Popen(args, shell=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        logger.info("[Copilot] Opened in VS Code: %s%s", path, f" line {line}" if line else "")
        return True
    except FileNotFoundError:
        logger.error("[Copilot] `code` CLI not found. Is VS Code installed with PATH entry?")
        return False
    except Exception as exc:
        logger.error("[Copilot] Failed to open VS Code: %s", exc)
        return False


# ─────────────────────────────────────────────────────────────────────────────
# Intent parsing helpers
# ─────────────────────────────────────────────────────────────────────────────
# "open bujji", "open bujji in vs code", "open bujji project"
_OPEN_PROJECT_RE = re.compile(
    r"\bopen\s+(?:the\s+)?(?P<name>.+?)"
    r"(?:\s+(?:in|on|with|using)\s+(?:vs\s*code|vscode|visual\s+studio\s+code))??"
    r"(?:\s+(?:project|folder|directory|repo|workspace))?\s*$",
    re.IGNORECASE,
)

# "open file backend/voice_loop.py", "open file voice_loop.py line 42"
_OPEN_FILE_RE = re.compile(
    r"\bopen\s+file\s+(?P<path>.+?)(?:\s+(?:on\s+)?line\s+(?P<line>\d+))?\s*$",
    re.IGNORECASE,
)

# "analyse this code / analyze the whole code / check my code / review code / what's wrong with this"
_ANALYSE_RE = re.compile(
    r"\b(?:analy[sz]e?|inspect|audit|debug)\s+(?:(?:this|the|my|current)\s+)?(?:(?:whole|entire|full|complete|active)\s+)?(?:code|file|script|function|class|module)\b"
    r"|\bcheck\s+(?:(?:my|this|the)\s+)?(?:(?:whole|entire|full)\s+)?code\b"
    r"|\breview\s+(?:(?:my|this|the)\s+)?(?:(?:whole|entire|full)\s+)?code\b"
    r"|\bwhat(?:'?s|\s+is)\s+wrong\s+with\s+(?:this|the|my)?\s*(?:code|file)?\b"
    r"|\bfind\s+bugs?\b"
    r"|\bcode\s+review\b",
    re.IGNORECASE,
)

# "fix it / fix the code / apply the fix / go ahead"
_FIX_RE = re.compile(
    r"\bfix\s+(?:it|this|the\s+(?:code|bugs?|issues?|errors?))?\b"
    r"|\bapply\s+(?:the\s+)?fix\b"
    r"|\bgo\s+ahead\b"
    r"|\byes,?\s+fix\b",
    re.IGNORECASE,
)


def _parse_open_project(text: str) -> Optional[str]:
    """Extract project name from 'open <name>' utterances (excluding 'open file ...' and app launches)."""
    # Don't steal "open file ..." intents
    if re.search(r"\bopen\s+file\b", text, re.IGNORECASE):
        return None
    m = _OPEN_PROJECT_RE.search(text)
    if m:
        name = m.group("name").strip()
        lowered = re.sub(r"\s+", " ", name.lower()).strip()
        # Reject noise words, IDE app launches ("open VS Code app"), and web/media apps
        if (
            lowered in {
                "a", "an", "the", "vs", "vscode", "vs code", "visual studio", "visual studio code",
                "code", "vs code app", "vscode app", "visual studio code app",
                "youtube", "youtube music", "spotify", "google", "gmail",
                "whatsapp", "chrome", "edge", "browser", "music",
            }
            or lowered.endswith((" app", " application"))
            or re.search(r"\b(?:and\s+play|youtube|spotify)\b", lowered)
        ):
            return None
        return name
    return None


def _parse_open_file(text: str) -> Optional[tuple[str, Optional[int]]]:
    """Extract (filepath, optional_line) from 'open file ...' utterances."""
    m = _OPEN_FILE_RE.search(text)
    if not m:
        return None
    path = m.group("path").strip()
    # Reject empty paths or noise-only tokens like "on" from "open file on line N"
    if not path or path.lower() in {"on", "the", "a", "an"}:
        return None
    # Require path to look like a real filesystem token (contains . / \ or is alphanumeric)
    if not re.search(r"[./\\]|\w{2}", path):
        return None
    line_str = m.group("line")
    line = int(line_str) if line_str else None
    return path, line


# ─────────────────────────────────────────────────────────────────────────────
# Phase 2 + 3 stubs (wired in next phases)
# ─────────────────────────────────────────────────────────────────────────────
def _handle_analyse(user_text: str) -> str:
    """Phase 2: analyse active code. Stub returns a friendly message until Phase 2 is wired."""
    try:
        from copilot.analyzer import run_analysis  # noqa: F401 — Phase 2
        return run_analysis(user_text)
    except ImportError:
        return (
            "Code analysis is coming in Phase 2! For now, I can open projects and files. "
            "Say 'Bujji, open bujji' to try it."
        )


def _handle_fix(user_text: str) -> str:
    """Phase 3: fix code. Stub until Phase 3 is wired."""
    try:
        from copilot.fixer import run_fix  # noqa: F401 — Phase 3
        return run_fix(user_text)
    except ImportError:
        return (
            "Code fixing is coming in Phase 3! Analysis must run first. "
            "Say 'Bujji, analyse this code' to get started."
        )


# ─────────────────────────────────────────────────────────────────────────────
# Main handler
# ─────────────────────────────────────────────────────────────────────────────
def copilot_tool_handler(user_text: str) -> Optional[str]:
    """
    Entry point registered with ToolRouter.
    Returns a spoken response string, or None if the utterance is not a copilot command.
    """
    text = (user_text or "").strip()

    # ── Fix intent (Phase 3) ─────────────────────────────────────────────────
    if _FIX_RE.search(text):
        logger.info("[Copilot] Fix intent detected")
        return _handle_fix(text)

    # ── Analyse intent (Phase 2) ─────────────────────────────────────────────
    if _ANALYSE_RE.search(text):
        logger.info("[Copilot] Analyse intent detected")
        return _handle_analyse(text)

    # ── Open file intent ─────────────────────────────────────────────────────
    file_result = _parse_open_file(text)
    if file_result is not None:
        raw_path, line = file_result
        # Resolve relative paths relative to the project root
        path = Path(raw_path)
        if not path.is_absolute():
            root = Path(__file__).resolve().parents[2]
            candidate = root / raw_path
            if candidate.exists():
                path = candidate
            else:
                # Try searching inside backend/
                backend_candidate = root / "backend" / raw_path
                if backend_candidate.exists():
                    path = backend_candidate
        abs_path = str(path)
        logger.info("[Copilot] Open file intent: %s line=%s", abs_path, line)
        if _open_in_vscode(abs_path, line):
            tail = path.name
            line_note = f" on line {line}" if line else ""
            return f"Opening {tail}{line_note} in VS Code."
        return "I couldn't open VS Code. Make sure the 'code' command is on your PATH."

    # ── Open project intent ──────────────────────────────────────────────────
    project_name = _parse_open_project(text)
    if project_name is not None:
        resolved = _resolve_project(project_name)
        logger.info("[Copilot] Open project intent: %r → %s", project_name, resolved)
        if resolved is None:
            # Only claim this command if user explicitly asked for VS Code or a code workspace
            if any(k in text.lower() for k in ("vs code", "vscode", "visual studio", "project", "workspace", "repo")):
                return (
                    f"I don't know a project called '{project_name}'. "
                    "Add it to config/copilot_projects.json and I'll remember it."
                )
            return None
        if _open_in_vscode(resolved):
            display = Path(resolved).name
            return f"Opening {display} in VS Code."
        return "I couldn't open VS Code. Make sure the 'code' command is on your PATH."

    return None  # Not a copilot command; let LLM handle it


# ─────────────────────────────────────────────────────────────────────────────
# Keywords exported for ToolRouter registration (used in tools/__init__.py)
# ─────────────────────────────────────────────────────────────────────────────
COPILOT_KEYWORDS = [
    # Open project
    r"\bopen\s+(?!file\b)\S",
    r"\bopen\s+(?:the\s+)?\S+\s+(?:in|on)\s+(?:vs\s*code|vscode|visual\s+studio)\b",
    r"\bopen\s+(?:the\s+)?\S+\s+(?:project|folder|workspace|repo)\b",
    # Open file
    r"\bopen\s+file\b",
    r"\bopen\s+file\s+\S",
    # Analyse
    r"\banaly[sz]e?\s+(?:(?:this|the|my|current)\s+)?(?:(?:whole|entire|full|complete|active)\s+)?(?:code|file|script|function|class|module)\b",
    r"\bcheck\s+(?:(?:my|this|the)\s+)?(?:(?:whole|entire|full)\s+)?code\b",
    r"\breview\s+(?:(?:my|this|the)\s+)?(?:(?:whole|entire|full)\s+)?code\b",
    r"\bwhat(?:'?s|\s+is)\s+wrong\s+with\s+(?:this|the|my)?\s*(?:code|file)?\b",
    r"\bfind\s+bugs?\b",
    r"\bcode\s+review\b",
    r"\binspect\s+(?:(?:this|the|my)\s+)?(?:code|file)\b",
    r"\baudit\s+(?:(?:this|the|my)\s+)?(?:code|file)\b",
    r"\bdebug\s+(?:(?:this|the|my)\s+)?(?:code|file)\b",
    # Fix
    r"\bfix\s+(?:it|this|the\s+(?:code|bugs?|issues?|errors?))?\b",
    r"\bapply\s+(?:the\s+)?fix\b",
]
