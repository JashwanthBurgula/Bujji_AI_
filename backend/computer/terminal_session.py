"""
backend/computer/terminal_session.py -- Autonomous PowerShell & Terminal Execution Session.

Features:
- State-aware execution context: maintains working directory across commands.
- Process-tree timeout guard: cleans up child and grandchild processes using psutil.
- Output capping & ANSI code sanitization.
- Three-Ring Safety Guardrail Model:
    * Ring 0 (Safe / Autonomous): Read-only commands (dir, git status, Get-Process, pytest, etc.)
    * Ring 1 (Cautious / Notice): Non-destructive state modifications (mkdir, git commit, npm install, etc.)
    * Ring 2 (Critical / Confirmation): Destructive actions (rm, del, taskkill, git reset --hard, etc.)
    * BLOCKED: Irreversible catastrophic operations (formatting system drives, disk wiping, fork bombs).
"""
from __future__ import annotations

import enum
import logging
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import psutil

logger = logging.getLogger("bujji.computer.terminal")

# Output length cap to prevent context blowup
DEFAULT_MAX_OUTPUT_CHARS = 8000
DEFAULT_TIMEOUT_SECONDS = 30.0


class SafetyRing(enum.IntEnum):
    RING_0_SAFE = 0        # Autonomous, read-only
    RING_1_CAUTIOUS = 1    # Spoken notice, non-destructive mutation
    RING_2_CRITICAL = 2    # Explicit user confirmation required
    BLOCKED = 99           # Completely forbidden


@dataclass
class ExecutionResult:
    command: str
    exit_code: int
    stdout: str
    stderr: str
    duration_seconds: float
    cwd: str
    timed_out: bool = False
    safety_ring: SafetyRing = SafetyRing.RING_0_SAFE
    requires_confirmation: bool = False
    confirmation_prompt: Optional[str] = None

    @property
    def success(self) -> bool:
        return self.exit_code == 0 and not self.timed_out and not self.requires_confirmation

    @property
    def combined_output(self) -> str:
        out = (self.stdout or "").strip()
        err = (self.stderr or "").strip()
        if out and err:
            return f"{out}\n\n[Error Output]:\n{err}"
        return out or err or "(no output)"


# ── Safety Classifiers & Patterns ───────────────────────────────────────────────

_BLOCKED_PATTERNS = [
    re.compile(r"\bformat\s+[a-z]:", re.IGNORECASE),
    re.compile(r"\bformat-volume\b", re.IGNORECASE),
    re.compile(r"\bdiskpart\b", re.IGNORECASE),
    re.compile(r"\bdel(ete)?\s+.*[\\/]windows[\\/]", re.IGNORECASE),
    re.compile(r"\bdel(ete)?\s+.*[\\/]system32\b", re.IGNORECASE),
    re.compile(r"\brmdir\s+.*[\\/]windows\b", re.IGNORECASE),
    re.compile(r"\bremove-item\s+.*[\\/]windows\b", re.IGNORECASE),
    re.compile(r":\(\)\s*\{.*:\|:&\s*\};:", re.IGNORECASE),  # fork bomb
]

_RING_2_PATTERNS = [
    re.compile(r"\b(rm|del|erase|remove-item)\b", re.IGNORECASE),
    re.compile(r"\b(rmdir|rd)\b", re.IGNORECASE),
    re.compile(r"\b(taskkill|stop-process)\b", re.IGNORECASE),
    re.compile(r"\bgit\s+reset\s+--hard\b", re.IGNORECASE),
    re.compile(r"\bgit\s+clean\s+-[a-z]*f", re.IGNORECASE),
    re.compile(r"\bgit\s+push\s+.*--force", re.IGNORECASE),
    re.compile(r"\bdrop\s+(database|table)\b", re.IGNORECASE),
    re.compile(r"\btruncate\s+table\b", re.IGNORECASE),
    re.compile(r"\bset-itemproperty\s+.*hklm:", re.IGNORECASE),
    re.compile(r"\breg\s+(delete|add)\s+hklm", re.IGNORECASE),
    re.compile(r"\bshutdown\b", re.IGNORECASE),
    re.compile(r"\brestart-computer\b", re.IGNORECASE),
]

_RING_1_PATTERNS = [
    re.compile(r"\b(mkdir|md|new-item)\b", re.IGNORECASE),
    re.compile(r"\b(cp|copy|copy-item)\b", re.IGNORECASE),
    re.compile(r"\b(mv|move|move-item|ren|rename-item)\b", re.IGNORECASE),
    re.compile(r"\bgit\s+(commit|add|checkout|branch|merge|rebase|pull|stash)\b", re.IGNORECASE),
    re.compile(r"\b(npm|pnpm|yarn)\s+(install|add|remove|update)\b", re.IGNORECASE),
    re.compile(r"\bpip\s+(install|uninstall)\b", re.IGNORECASE),
    re.compile(r"\bset-content\b", re.IGNORECASE),
    re.compile(r"\bout-file\b", re.IGNORECASE),
    re.compile(r"\badd-content\b", re.IGNORECASE),
    re.compile(r">\s*[^\s]+", re.IGNORECASE),  # file redirection
    re.compile(r">>\s*[^\s]+", re.IGNORECASE),
]

_ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def sanitize_terminal_output(text: str, max_chars: int = DEFAULT_MAX_OUTPUT_CHARS) -> str:
    """Removes ANSI color/formatting codes and truncates excessive output cleanly."""
    if not text:
        return ""
    clean = _ANSI_ESCAPE_RE.sub("", text)
    if len(clean) > max_chars:
        half = max_chars // 2
        return (
            clean[:half]
            + f"\n\n... [Output truncated: {len(clean) - max_chars} characters omitted] ...\n\n"
            + clean[-half:]
        )
    return clean


def classify_command_safety(command: str) -> Tuple[SafetyRing, Optional[str]]:
    """
    Evaluates a command against safety policies.
    Returns (SafetyRing, prompt_message_if_applicable).
    """
    cmd = command.strip()

    # 1. Check blocked patterns
    for pat in _BLOCKED_PATTERNS:
        if pat.search(cmd):
            return SafetyRing.BLOCKED, f"Command '{cmd}' violates critical system security policy and cannot be executed."

    # 2. Check Ring 2 (Critical / Confirmation required)
    for pat in _RING_2_PATTERNS:
        if pat.search(cmd):
            prompt = f"Bujji needs your confirmation to execute potentially destructive command: '{cmd}'. Shall I proceed?"
            return SafetyRing.RING_2_CRITICAL, prompt

    # 3. Check Ring 1 (Cautious / Verbal notice)
    for pat in _RING_1_PATTERNS:
        if pat.search(cmd):
            return SafetyRing.RING_1_CAUTIOUS, None

    # 4. Ring 0 (Safe read-only / execution)
    return SafetyRing.RING_0_SAFE, None


class TerminalSession:
    """
    Persistent terminal execution session on Windows.
    Maintains active working directory and executes commands via PowerShell.
    """

    def __init__(self, initial_cwd: Optional[Path | str] = None):
        if initial_cwd:
            self._cwd = Path(initial_cwd).resolve()
        else:
            # Anchor to backend directory if it exists, otherwise Path.cwd()
            backend_candidate = Path(__file__).resolve().parent.parent
            if (backend_candidate / "run.py").exists():
                self._cwd = backend_candidate.resolve()
            else:
                self._cwd = Path.cwd().resolve()
        if not self._cwd.exists():
            self._cwd = Path.home().resolve()
        self._execution_history: List[ExecutionResult] = []

    @property
    def cwd(self) -> Path:
        return self._cwd

    def set_cwd(self, path: Path | str) -> bool:
        """Changes the current working directory if it exists."""
        target = Path(path)
        if not target.is_absolute():
            target = (self._cwd / target).resolve()
        if target.exists() and target.is_dir():
            self._cwd = target
            logger.info("[TerminalSession] CWD changed to %s", self._cwd)
            return True
        logger.warning("[TerminalSession] Invalid directory path: %s", path)
        return False

    def execute(
        self,
        command: str,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS,
        confirmed: bool = False,
    ) -> ExecutionResult:
        """
        Executes a shell command via PowerShell inside the persistent CWD.
        If the command requires confirmation and `confirmed` is False, returns without executing.
        """
        cmd_str = command.strip()
        if not cmd_str:
            return ExecutionResult(
                command=command,
                exit_code=0,
                stdout="",
                stderr="",
                duration_seconds=0.0,
                cwd=str(self._cwd),
                safety_ring=SafetyRing.RING_0_SAFE,
            )

        # Handle built-in cd / Set-Location directly to keep state
        cd_match = re.match(r"^(?:cd|Set-Location|chdir)\s*(?:[\"']?(.*?)[\"']?)?$", cmd_str, re.IGNORECASE)
        if cd_match:
            dest = cd_match.group(1) or str(Path.home())
            dest = dest.strip().strip("\"'")
            if dest == "~":
                dest = str(Path.home())
            ok = self.set_cwd(dest)
            if ok:
                res = ExecutionResult(
                    command=command,
                    exit_code=0,
                    stdout=f"Directory changed to {self._cwd}",
                    stderr="",
                    duration_seconds=0.01,
                    cwd=str(self._cwd),
                    safety_ring=SafetyRing.RING_0_SAFE,
                )
            else:
                res = ExecutionResult(
                    command=command,
                    exit_code=1,
                    stdout="",
                    stderr=f"Path not found or not a directory: {dest}",
                    duration_seconds=0.01,
                    cwd=str(self._cwd),
                    safety_ring=SafetyRing.RING_0_SAFE,
                )
            self._execution_history.append(res)
            return res

        # Safety Classification
        ring, prompt = classify_command_safety(cmd_str)
        if ring == SafetyRing.BLOCKED:
            logger.warning("[TerminalSession] BLOCKED command rejected: %s", cmd_str)
            return ExecutionResult(
                command=command,
                exit_code=-1,
                stdout="",
                stderr=prompt or "Command blocked by security policy.",
                duration_seconds=0.0,
                cwd=str(self._cwd),
                safety_ring=ring,
            )

        if ring == SafetyRing.RING_2_CRITICAL and not confirmed:
            logger.info("[TerminalSession] Ring 2 command awaiting confirmation: %s", cmd_str)
            return ExecutionResult(
                command=command,
                exit_code=-2,
                stdout="",
                stderr="",
                duration_seconds=0.0,
                cwd=str(self._cwd),
                safety_ring=ring,
                requires_confirmation=True,
                confirmation_prompt=prompt,
            )

        # Build PowerShell invocation with virtualenv and backend in PATH / PYTHONPATH
        backend_dir = Path(__file__).resolve().parent.parent
        venv_scripts = backend_dir / "venv" / "Scripts"
        child_env = os.environ.copy()
        if venv_scripts.is_dir():
            child_env["PATH"] = str(venv_scripts) + os.pathsep + child_env.get("PATH", "")
            child_env["VIRTUAL_ENV"] = str(venv_scripts.parent)
        child_env["PYTHONPATH"] = str(backend_dir) + (os.pathsep + child_env["PYTHONPATH"] if "PYTHONPATH" in child_env else "")

        # Prefix with cd to ensure the session operates in the maintained CWD
        ps_command = f"Set-Location -LiteralPath '{str(self._cwd)}'; {cmd_str}"
        cmd_args = [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            ps_command,
        ]

        logger.info("[TerminalSession] Running: %s (in %s)", cmd_str, self._cwd)
        start_time = time.monotonic()
        proc: Optional[subprocess.Popen] = None
        timed_out = False
        stdout_str = ""
        stderr_str = ""
        exit_code = 0

        try:
            proc = subprocess.Popen(
                cmd_args,
                cwd=str(self._cwd),
                env=child_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
            )

            try:
                raw_out, raw_err = proc.communicate(timeout=timeout)
                stdout_str = sanitize_terminal_output(raw_out, max_output_chars)
                stderr_str = sanitize_terminal_output(raw_err, max_output_chars)
                exit_code = proc.returncode
            except subprocess.TimeoutExpired:
                timed_out = True
                logger.warning("[TerminalSession] Command timed out after %.1fs: %s", timeout, cmd_str)
                self._terminate_process_tree(proc.pid)
                stderr_str = f"Command timed out after {timeout:.1f} seconds. Process tree killed."
                exit_code = -100

        except Exception as e:
            logger.error("[TerminalSession] Execution exception for %s: %s", cmd_str, e, exc_info=True)
            stderr_str = f"Execution failed: {e}"
            exit_code = -1

        duration = time.monotonic() - start_time
        result = ExecutionResult(
            command=command,
            exit_code=exit_code,
            stdout=stdout_str,
            stderr=stderr_str,
            duration_seconds=round(duration, 3),
            cwd=str(self._cwd),
            timed_out=timed_out,
            safety_ring=ring,
        )
        self._execution_history.append(result)
        return result

    @staticmethod
    def _terminate_process_tree(pid: int) -> None:
        """Kills the process and all of its descendant processes using psutil."""
        try:
            parent = psutil.Process(pid)
            children = parent.children(recursive=True)
            for child in children:
                try:
                    child.terminate()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            parent.terminate()
            gone, alive = psutil.wait_procs([parent] + children, timeout=2.0)
            for p in alive:
                try:
                    p.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
        except Exception as e:
            logger.debug("[TerminalSession] Error killing pid %d: %s", pid, e)


# Global singleton instance for system-wide reuse
terminal_session = TerminalSession()
