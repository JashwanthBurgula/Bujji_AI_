"""
memory/__init__.py -- Bujji memory subsystem.

Phase 4 components:
  SessionMemory    -- in-RAM sliding-window session history
  ContextSummariser-- LLM-based session overflow compression
  LongTermMemory   -- SQLite + ChromaDB persistent memory (with LLM extraction)
  MemoryExtractor  -- LLM-powered personal fact extractor
  MemoryService    -- unified facade (shim for legacy imports)
"""
from .session    import SessionMemory, ConversationTurn
from .summariser import ContextSummariser
from .long_term  import LongTermMemory
from .extractor  import MemoryExtractor
from .service    import MemoryService

__all__ = [
    "SessionMemory",
    "ConversationTurn",
    "ContextSummariser",
    "LongTermMemory",
    "MemoryExtractor",
    "MemoryService",
]
