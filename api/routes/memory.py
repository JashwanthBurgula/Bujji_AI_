from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from typing import List, Optional
from datetime import datetime
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete, or_

from database.session import get_db
from api.dependencies.auth import get_current_user
from database.models import User, Memory
from loguru import logger

from memory.service import MemoryService

router = APIRouter()

class MemoryCreate(BaseModel):
    key: str
    value: str
    category: str = 'fact'
    importance: int = 5
    tags: List[str] = []

class MemoryItem(BaseModel):
    id: UUID
    category: str
    key: str
    value: str
    importance: int
    tags: List[str]
    created_at: datetime

class SearchRequest(BaseModel):
    query: str
    limit: int = 10

@router.get("/", response_model=List[MemoryItem])
async def get_memories(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    query = select(Memory).where(
        Memory.user_id == current_user.id
    ).order_by(Memory.created_at.desc()).limit(20)
    
    result = await db.execute(query)
    memories = result.scalars().all()
    
    return memories

@router.get("/search", response_model=List[MemoryItem])
async def search_memories(
    q: str = Query(...),
    limit: int = Query(10),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    service = MemoryService(db, str(current_user.id))

    if service.has_semantic:
        try:
            results = await service.semantic_search(q, limit=limit)
            if results:
                return results
        except Exception as e:
            logger.error(f"Semantic search failed: {e}")
            # Fallback to SQL

    # Fallback to SQL LIKE search
    return await service.search_sql(q, limit=limit)

@router.post("/", response_model=MemoryItem)
async def create_memory(
    memory_in: MemoryCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    service = MemoryService(db, str(current_user.id))
    new_memory = await service.add_memory(
        key=memory_in.key,
        value=memory_in.value,
        category=memory_in.category,
        importance=memory_in.importance,
        tags=memory_in.tags
    )

    return new_memory

@router.delete("/{memory_id}")
async def delete_memory(
    memory_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    # Use service to delete (will also attempt semantic deletion)
    service = MemoryService(db, str(current_user.id))
    ok = await service.delete_memory(memory_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Memory not found")

    return {"success": True, "message": "Memory deleted"}
