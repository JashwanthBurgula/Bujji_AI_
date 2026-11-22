"""
database/models.py — SQLAlchemy model compatibility shim.

The Conversation model was imported by conversation_service.py.
This stub satisfies the import without requiring SQLAlchemy or PostgreSQL.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Conversation:
    """
    In-memory stand-in for the old SQLAlchemy Conversation ORM model.
    Used only by ConversationService, which now runs against NullSession.
    """
    user_id:    str   = ""
    session_id: str   = ""
    role:       str   = "user"
    content:    str   = ""
    language:   Optional[str] = None
    tool_name:  Optional[str] = None

    # Fields that get populated on "save"
    id:         str   = field(default_factory=lambda: str(uuid.uuid4()))
    created_at: str   = field(default_factory=lambda: datetime.utcnow().isoformat())
