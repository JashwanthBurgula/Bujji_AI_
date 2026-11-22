"""Strict requirements.txt validation.

Model-written dependency lists are untrusted input: a hallucinated or typosquatted
name, a URL, or a pip option such as ``--index-url`` could compromise the machine.
We therefore accept only plain ``name[extras] <specifiers>`` lines, and the caller
shows the list to the user before anything is installed.
"""

from __future__ import annotations

import re

from .errors import CodeForgeError

_SPEC = r"(?:[<>=!~]=?|===)\s*[A-Za-z0-9.*+!_-]+"
_LINE = re.compile(
    rf"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?(?:\[[A-Za-z0-9,._-]+\])?"
    rf"(?:\s*{_SPEC}(?:\s*,\s*{_SPEC})*)?$"
)


def parse_requirements(text: str) -> list[str]:
    """Return clean requirement lines, or raise if any line is not a plain package spec."""
    requirements: list[str] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if not _LINE.match(line):
            raise CodeForgeError(
                f"requirements.txt line {number} is not a plain package name "
                f"(refusing to install it): {raw.strip()!r}"
            )
        requirements.append(line)
    return requirements
