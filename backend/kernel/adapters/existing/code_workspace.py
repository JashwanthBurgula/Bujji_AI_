"""Safe code/copilot adapter: workspace allowlist, secret-stripped env, diff preview, git undo."""

from __future__ import annotations

import difflib
import os
import subprocess
from pathlib import Path
from typing import Dict, Mapping, Optional, Sequence

from kernel.contracts.errors import PolicyDeniedError
from kernel.policy.provenance import is_path_within_workspaces

_SECRET_SUBSTRINGS = ("API_KEY", "SECRET", "TOKEN", "PASSWORD", "CREDENTIAL", "PRIVATE_KEY", "AUTH")


def strip_secrets_from_env(env: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """Return a clean subprocess environment with credentials/tokens removed."""
    source = dict(os.environ if env is None else env)
    clean: Dict[str, str] = {}
    for k, v in source.items():
        key_up = k.upper()
        if any(tok in key_up for tok in _SECRET_SUBSTRINGS):
            continue
        clean[k] = v
    return clean


def preview_diff(old_text: str, new_text: str, *, filename: str = "file") -> str:
    """Generate a compact unified diff preview before applying any edit."""
    return "".join(
        difflib.unified_diff(
            old_text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            fromfile=f"a/{filename}",
            tofile=f"b/{filename}",
        )
    )


class CodeWorkspaceAdapter:
    """Guards code/file edits inside trusted workspaces with real git-commit undo checkpoints."""

    def __init__(self, trusted_workspaces: Sequence[str]) -> None:
        self.trusted_workspaces = list(trusted_workspaces)

    def assert_trusted_path(self, target_path: Path | str) -> Path:
        if not is_path_within_workspaces(str(target_path), self.trusted_workspaces):
            raise PolicyDeniedError(
                f"Refusing code action outside trusted workspace: {target_path}",
                details={"target": str(target_path)},
            )
        return Path(target_path).expanduser().resolve()

    def create_git_checkpoint(self, repo_root: Path | str, rel_file: str, *, message: str = "bujji checkpoint") -> str:
        """Commit the current file state and return its commit SHA for instant undo."""
        root = self.assert_trusted_path(repo_root)
        target = self.assert_trusted_path(root / rel_file)
        if not target.exists():
            raise FileNotFoundError(f"Checkpoint target missing: {target}")
        env = strip_secrets_from_env()
        subprocess.run(["git", "add", "--", rel_file], cwd=str(root), env=env, check=True, timeout=10, capture_output=True)
        # Allow empty commit if already clean so we always return a valid HEAD SHA.
        subprocess.run(
            ["git", "commit", "--allow-empty", "-m", message],
            cwd=str(root),
            env=env,
            check=True,
            timeout=10,
            capture_output=True,
        )
        sha_proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(root),
            env=env,
            check=True,
            timeout=10,
            capture_output=True,
            text=True,
        )
        return sha_proc.stdout.strip()

    def restore_git_checkpoint(self, repo_root: Path | str, rel_file: str, checkpoint_sha: str) -> None:
        """Restore a file strictly to a previously saved checkpoint commit SHA."""
        root = self.assert_trusted_path(repo_root)
        self.assert_trusted_path(root / rel_file)
        if not checkpoint_sha or len(checkpoint_sha) < 7 or any(c not in "0123456789abcdefABCDEF" for c in checkpoint_sha):
            raise ValueError(f"Invalid checkpoint SHA: {checkpoint_sha!r}")
        env = strip_secrets_from_env()
        subprocess.run(
            ["git", "checkout", checkpoint_sha, "--", rel_file],
            cwd=str(root),
            env=env,
            check=True,
            timeout=10,
            capture_output=True,
        )
