from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import List, Optional
from datetime import datetime, timezone
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete, update

from database.session import get_db
from api.dependencies.auth import get_current_user
from database.models import User, Note

router = APIRouter()

class NoteCreate(BaseModel):
    title: str
    content: str
    tags: List[str] = []
    pinned: bool = False

class NoteUpdate(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    tags: Optional[List[str]] = None
    pinned: Optional[bool] = None

class NoteItem(BaseModel):
    id: UUID
    title: str
    content: str
    tags: List[str]
    pinned: bool
    created_at: datetime
    updated_at: datetime

@router.get("/", response_model=List[NoteItem])
async def list_notes(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    query = select(Note).where(
        Note.user_id == current_user.id
    ).order_by(Note.pinned.desc(), Note.created_at.desc())
    
    result = await db.execute(query)
    return result.scalars().all()

@router.get("/{note_id}", response_model=NoteItem)
async def get_note(
    note_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    query = select(Note).where(
        Note.id == note_id,
        Note.user_id == current_user.id
    )
    result = await db.execute(query)
    note = result.scalar_one_or_none()
    
    if not note:
        raise HTTPException(status_code=404, detail="Note not found")
        
    return note

@router.post("/", response_model=NoteItem)
async def create_note(
    note_in: NoteCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    new_note = Note(
        user_id=current_user.id,
        title=note_in.title,
        content=note_in.content,
        tags=note_in.tags,
        pinned=note_in.pinned
    )
    
    db.add(new_note)
    await db.commit()
    await db.refresh(new_note)
    
    return new_note

@router.put("/{note_id}", response_model=NoteItem)
async def update_note(
    note_id: UUID,
    note_in: NoteUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    query = select(Note).where(
        Note.id == note_id,
        Note.user_id == current_user.id
    )
    result = await db.execute(query)
    note = result.scalar_one_or_none()
    
    if not note:
        raise HTTPException(status_code=404, detail="Note not found")
        
    update_data = note_in.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(note, key, value)
        
    note.updated_at = datetime.now(timezone.utc)
    
    await db.commit()
    await db.refresh(note)
    
    return note

@router.delete("/{note_id}")
async def delete_note(
    note_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    query = delete(Note).where(
        Note.id == note_id,
        Note.user_id == current_user.id
    )
    result = await db.execute(query)
    
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Note not found")
        
    await db.commit()
    return {"success": True, "message": "Note deleted"}
