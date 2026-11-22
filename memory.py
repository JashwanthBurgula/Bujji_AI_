"""Compatibility shim to ensure 'import memory.service' works under pytest collection.
This module sets __path__ to point to the memory/ directory so Python treats this module as a package
loader and still resolves submodules like memory.service.
"""
import os

__path__ = [os.path.join(os.path.dirname(__file__), 'memory')]
# re-export common symbols for convenience
try:
    from memory.service import MemoryService  # type: ignore
except Exception:
    # Import may fail in test collection; allow lazy import
    MemoryService = None

__all__ = ['MemoryService']
