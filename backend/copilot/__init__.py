"""
copilot/__init__.py — Bujji Code Copilot backend package.

Exposes the two public entry points used by tools/copilot_tool.py:
  run_analysis(user_text)  → str   (Phase 2)
  run_fix(user_text)       → str   (Phase 3)
"""
from copilot.analyzer import run_analysis   # noqa: F401
from copilot.fixer import run_fix          # noqa: F401

__all__ = ["run_analysis", "run_fix"]
