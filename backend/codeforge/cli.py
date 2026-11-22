"""Tiny REPL for trying CodeForge without the full Bujji voice stack."""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from .config import Settings
from .errors import CodeForgeError
from .forge import CodeForge
from .llm import llm_from_env
from .skill import CodeForgeSkill

_EXIT_WORDS = {"quit", "exit", "bye"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="codeforge", description="Bujji CodeForge REPL")
    parser.add_argument("--root", type=Path, help="folder for generated projects")
    parser.add_argument("-v", "--verbose", action="store_true", help="show debug logging")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING)
    try:
        settings = Settings.from_env()
        if args.root:
            settings = Settings(**{**_as_kwargs(settings), "workspace_root": args.root})
        skill = CodeForgeSkill(CodeForge(llm_from_env(), settings))
    except CodeForgeError as exc:
        print(f"Configuration problem: {exc}", file=sys.stderr)
        return 2

    print("CodeForge ready. Try: 'write a code on text to speech', 'run it', 'test it', 'quit'.")
    while True:
        try:
            line = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line.lower() in _EXIT_WORDS:
            return 0
        reply = skill.handle(line)
        print(f"bujji> {reply.speech}")
        if reply.details:
            print(reply.details)


def _as_kwargs(settings: Settings) -> dict[str, object]:
    return {name: getattr(settings, name) for name in Settings.__slots__}  # type: ignore[attr-defined]


if __name__ == "__main__":
    raise SystemExit(main())
