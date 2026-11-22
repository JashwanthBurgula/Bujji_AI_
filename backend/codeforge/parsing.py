"""Parse the model's ``### FILE:`` blocks into a validated ``{name: content}`` dict."""

from __future__ import annotations

import re

from .errors import GenerationError, WorkspaceError
from .workspace import validate_relative_path

_FILE_BLOCK = re.compile(
    r"^### FILE:[ \t]*(?P<name>\S+)[ \t]*\n```[^\n]*\n(?P<body>.*?)\n```[ \t]*$",
    re.MULTILINE | re.DOTALL,
)


def parse_files(raw: str, *, max_files: int, max_file_bytes: int) -> dict[str, str]:
    """Extract files from ``raw``; raise ``GenerationError`` describing any defect."""
    files: dict[str, str] = {}
    for match in _FILE_BLOCK.finditer(raw):
        name = match["name"].strip("`*:")
        try:
            validate_relative_path(name)
        except WorkspaceError as exc:
            raise GenerationError(str(exc)) from exc
        if name in files:
            raise GenerationError(f"File {name!r} was returned more than once")
        body = match["body"]
        if len(body.encode("utf-8")) > max_file_bytes:
            raise GenerationError(f"File {name!r} is larger than {max_file_bytes} bytes")
        files[name] = body.rstrip() + "\n"
        if len(files) > max_files:
            raise GenerationError(f"More than {max_files} files were returned")

    if not files:
        raise GenerationError("No files found. Use exactly the '### FILE: name' + fenced code block format.")
    return files
