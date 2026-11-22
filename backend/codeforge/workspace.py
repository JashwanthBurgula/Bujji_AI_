"""Project folders on disk, with path-traversal protection and atomic writes."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .errors import WorkspaceError

ALLOWED_SUFFIXES = frozenset({".py", ".txt", ".md", ".toml", ".json"})
_SKIP_DIRS = frozenset({".venv", "venv", "__pycache__", ".git", ".pytest_cache", "node_modules"})
_REL_PATH = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*(/[A-Za-z0-9_][A-Za-z0-9_.\-]*)*$")
_STATE_FILE = ".bujji_state.json"


def slugify(text: str, max_len: int = 40) -> str:
    """Turn a spoken topic into a safe snake_case folder name."""
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    slug = slug[:max_len].strip("_")
    return slug or "project"


def validate_relative_path(name: str) -> str:
    """Accept only simple relative paths with an allowed extension."""
    if not _REL_PATH.match(name) or ".." in name.split("/"):
        raise WorkspaceError(f"Unsafe or invalid file name: {name!r}")
    suffix = Path(name).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise WorkspaceError(f"File type {suffix or '(none)'!r} is not allowed: {name!r}")
    return name


@dataclass(frozen=True, slots=True)
class Project:
    """A generated project directory."""

    name: str
    path: Path

    @property
    def main_file(self) -> Path:
        return self.path / "main.py"


class Workspace:
    """Owns the folder where Bujji keeps every generated project."""

    def __init__(self, root: Path) -> None:
        self.root = root.expanduser().resolve()

    # ------------------------------------------------------------------ projects
    def create_project(self, topic: str) -> Project:
        """Create a new, uniquely named project directory for ``topic``."""
        self.root.mkdir(parents=True, exist_ok=True)
        base = slugify(topic)
        for index in range(1, 1000):
            name = base if index == 1 else f"{base}_{index}"
            path = self.root / name
            try:
                path.mkdir()
            except FileExistsError:
                continue
            return Project(name=name, path=path)
        raise WorkspaceError(f"Could not find a free folder name for {base!r}")

    def get_project(self, name: str) -> Project:
        """Look up an existing project by folder name."""
        if not re.fullmatch(r"[a-z0-9_]+", name):
            raise WorkspaceError(f"Invalid project name: {name!r}")
        path = self.root / name
        if not path.is_dir():
            raise WorkspaceError(f"No project named {name!r}")
        return Project(name=name, path=path)

    def find_project(self, query: str) -> Project | None:
        """Fuzzy match a spoken project name against existing projects in workspace."""
        if not self.root.is_dir() or not (query or "").strip():
            return None
        slug = slugify(query)
        # 1. Exact slug match
        p = self.root / slug
        if p.is_dir():
            return Project(name=slug, path=p)

        # 2. Existing project directory names
        try:
            projects = [d.name for d in self.root.iterdir() if d.is_dir() and not d.name.startswith(".")]
        except OSError:
            return None
        if not projects:
            return None

        # Check substring / word overlap
        q_clean = query.lower().replace("_", " ").replace("-", " ")
        words = [w for w in q_clean.split() if w not in ("the", "game", "code", "project", "app", "on", "a", "an", "this", "that")]
        if words:
            for proj_name in projects:
                proj_clean = proj_name.lower().replace("_", " ")
                if all(w in proj_clean for w in words):
                    return Project(name=proj_name, path=self.root / proj_name)

        # Difflib close match
        import difflib
        matches = difflib.get_close_matches(slug, projects, n=1, cutoff=0.45)
        if matches:
            return Project(name=matches[0], path=self.root / matches[0])

        return None

    def last_project(self) -> Project | None:
        """The project most recently written, or ``None``."""
        state = self.root / _STATE_FILE
        try:
            name = json.loads(state.read_text(encoding="utf-8")).get("last_project")
            return self.get_project(name) if isinstance(name, str) else None
        except (OSError, ValueError, WorkspaceError):
            return None

    def set_last_project(self, project: Project) -> None:
        self._atomic_write(self.root / _STATE_FILE, json.dumps({"last_project": project.name}))

    # --------------------------------------------------------------------- files
    def write_files(self, project: Project, files: Mapping[str, str]) -> list[Path]:
        """Write ``files`` inside ``project``; refuse anything that escapes it."""
        base = project.path.resolve()
        written: list[Path] = []
        for name, content in files.items():
            validate_relative_path(name)
            target = (base / name).resolve()
            if not target.is_relative_to(base):
                raise WorkspaceError(f"File escapes project directory: {name!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            self._atomic_write(target, content)
            written.append(target)
        return written

    def read_files(
        self, project: Project, *, max_files: int = 20, max_bytes: int = 200_000
    ) -> dict[str, str]:
        """Read the project's source files (skipping virtualenvs and caches)."""
        base = project.path.resolve()
        found: dict[str, str] = {}
        for current, dirs, names in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
            for filename in sorted(names):
                path = Path(current) / filename
                if path.suffix.lower() not in ALLOWED_SUFFIXES or path.is_symlink():
                    continue
                if path.stat().st_size > max_bytes:
                    continue
                relative = path.relative_to(base).as_posix()
                found[relative] = path.read_text(encoding="utf-8", errors="replace")
                if len(found) >= max_files:
                    return found
        return found

    @staticmethod
    def _atomic_write(target: Path, content: str) -> None:
        temp = target.with_name(target.name + ".tmp")
        temp.write_text(content, encoding="utf-8", newline="\n")
        os.replace(temp, target)
