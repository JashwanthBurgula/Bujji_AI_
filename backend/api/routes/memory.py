"""
api/routes/memory.py — Long-term memory management endpoints.

Endpoints
---------
GET  /api/memories
    List all stored long-term memories for the current user.
    Optionally filter by category (?category=preferences).

GET  /api/memories/search
    Semantic + keyword search across memories (?q=...).

POST /api/memories
    Manually save a memory (key, value, category, importance).

DELETE /api/memories/{key}
    Forget a specific memory by its exact key_text.

DELETE /api/memories
    Forget ALL memories matching a topic (?topic=...).

GET  /api/memories/categories
    List the available memory categories.
"""
from __future__ import annotations

import logging
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from api.dependencies import get_ltm

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/memories", tags=["memory"])


# ── Request / response models ────────────────────────────────────────────────

class MemoryItem(BaseModel):
    key_text:   str
    value_text: str
    category:   str   = "facts"
    importance: int   = 5

class MemoryListResponse(BaseModel):
    memories: List[MemoryItem]
    total:    int

class SaveMemoryRequest(BaseModel):
    key:        str           = Field(..., description="Short label (e.g. 'favourite colour')")
    value:      str           = Field(..., description="The fact to remember")
    category:   str           = Field("facts",  description="Memory category")
    importance: int           = Field(5, ge=1, le=10, description="Importance 1-10")

    model_config = {
        "json_schema_extra": {
            "example": {
                "key":        "favourite colour",
                "value":      "My favourite colour is black",
                "category":   "preferences",
                "importance": 7,
            }
        }
    }

class SaveMemoryResponse(BaseModel):
    status: str
    key:    str

class ForgetResponse(BaseModel):
    status:  str
    deleted: int


# ── GET /api/memories ─────────────────────────────────────────────────────────

@router.get("", response_model=MemoryListResponse)
async def list_memories(
    category: Optional[str] = Query(None, description="Filter by category (e.g. 'preferences')"),
):
    """
    Return all stored long-term memories for the current user.
    Pass ?category=preferences to filter by type.
    """
    ltm = get_ltm()
    if ltm is None:
        raise HTTPException(status_code=503, detail="Long-term memory not yet initialised.")

    rows = await run_in_threadpool(ltm.get_all_memories, category)
    items = [
        MemoryItem(
            key_text=r["key_text"],
            value_text=r["value_text"],
            category=r.get("category", "facts"),
            importance=r.get("importance", 5),
        )
        for r in rows
    ]
    return MemoryListResponse(memories=items, total=len(items))


# ── GET /api/memories/search ──────────────────────────────────────────────────

@router.get("/search", response_model=MemoryListResponse)
async def search_memories(
    q:     str = Query(..., description="Search query"),
    limit: int = Query(8, ge=1, le=50, description="Max results"),
):
    """
    Search long-term memories using keyword + semantic matching.
    """
    ltm = get_ltm()
    if ltm is None:
        raise HTTPException(status_code=503, detail="Long-term memory not yet initialised.")

    rows = await run_in_threadpool(ltm.search_memories, q, limit)
    items = [
        MemoryItem(
            key_text=r["key_text"],
            value_text=r["value_text"],
            category=r.get("category", "facts"),
            importance=r.get("importance", 5),
        )
        for r in rows
    ]
    return MemoryListResponse(memories=items, total=len(items))


# ── GET /api/memories/categories ─────────────────────────────────────────────

@router.get("/categories")
async def list_categories():
    """List all valid memory category names."""
    return {
        "categories": [
            "identity", "relationships", "education", "career",
            "preferences", "health", "location", "important_dates",
            "goals", "skills", "contacts", "facts",
        ]
    }


# ── POST /api/memories ────────────────────────────────────────────────────────

@router.post("", response_model=SaveMemoryResponse, status_code=201)
async def save_memory(req: SaveMemoryRequest):
    """
    Manually store a memory. Upserts if the same key already exists.
    """
    ltm = get_ltm()
    if ltm is None:
        raise HTTPException(status_code=503, detail="Long-term memory not yet initialised.")

    try:
        await run_in_threadpool(
            ltm.save_memory,
            req.key,
            req.value,
            req.category,
            req.importance,
            "api",          # source label
        )
        logger.info("memory API: saved key='%s' category=%s", req.key, req.category)
        return SaveMemoryResponse(status="saved", key=req.key)
    except Exception as e:
        logger.error("memory API: save failed: %s", e)
        raise HTTPException(status_code=500, detail=f"Failed to save memory: {e}")


# ── DELETE /api/memories/{key} ────────────────────────────────────────────────

@router.delete("/{key}", response_model=ForgetResponse)
async def forget_by_key(key: str):
    """
    Delete the memory with this exact key_text value.
    Uses forget_topic() internally — will also delete partial matches.
    """
    ltm = get_ltm()
    if ltm is None:
        raise HTTPException(status_code=503, detail="Long-term memory not yet initialised.")

    deleted = await run_in_threadpool(ltm.forget_topic, key)
    if deleted == 0:
        raise HTTPException(status_code=404, detail=f"No memory found matching key '{key}'")
    logger.info("memory API: deleted %d memories for key='%s'", deleted, key)
    return ForgetResponse(status="deleted", deleted=deleted)


# ── DELETE /api/memories (topic-based) ───────────────────────────────────────

@router.delete("", response_model=ForgetResponse)
async def forget_topic(
    topic: str = Query(..., description="Topic keyword to forget (e.g. 'mother')"),
):
    """
    Delete all memories whose key or value contains the given topic keyword.
    This is the same as saying \"forget my mother\" in a voice conversation.
    """
    ltm = get_ltm()
    if ltm is None:
        raise HTTPException(status_code=503, detail="Long-term memory not yet initialised.")

    deleted = await run_in_threadpool(ltm.forget_topic, topic)
    logger.info("memory API: forgot topic='%s' (%d deleted)", topic, deleted)
    return ForgetResponse(status="forgotten", deleted=deleted)
