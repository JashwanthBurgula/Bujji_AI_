from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import List, Optional
from datetime import datetime, timezone
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete

from database.session import get_db
from api.dependencies.auth import get_current_user
from database.models import User, Reminder

router = APIRouter()

class ReminderCreate(BaseModel):
    title: str
    message: str
    due_time: datetime
    recurring: bool = False
    recur_pattern: str = ''

class ReminderUpdate(BaseModel):
    title: Optional[str] = None
    message: Optional[str] = None
    due_time: Optional[datetime] = None
    completed: Optional[bool] = None
    recurring: Optional[bool] = None
    recur_pattern: Optional[str] = None

class ReminderItem(BaseModel):
    id: UUID
    title: str
    message: str
    due_time: datetime
    completed: bool
    recurring: bool
    recur_pattern: str
    created_at: datetime

@router.get("/", response_model=List[ReminderItem])
async def list_upcoming_reminders(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    now = datetime.now(timezone.utc)
    query = select(Reminder).where(
        Reminder.user_id == current_user.id,
        Reminder.completed == False,
        Reminder.due_time >= now
    ).order_by(Reminder.due_time.asc())
    
    result = await db.execute(query)
    return result.scalars().all()

@router.get("/all", response_model=List[ReminderItem])
async def list_all_reminders(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    query = select(Reminder).where(
        Reminder.user_id == current_user.id
    ).order_by(Reminder.due_time.asc())
    
    result = await db.execute(query)
    return result.scalars().all()

@router.post("/", response_model=ReminderItem)
async def create_reminder(
    reminder_in: ReminderCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    new_reminder = Reminder(
        user_id=current_user.id,
        title=reminder_in.title,
        message=reminder_in.message,
        due_time=reminder_in.due_time,
        recurring=reminder_in.recurring,
        recur_pattern=reminder_in.recur_pattern,
        completed=False
    )
    
    db.add(new_reminder)
    await db.commit()
    await db.refresh(new_reminder)
    
    return new_reminder

@router.put("/{reminder_id}", response_model=ReminderItem)
async def update_reminder(
    reminder_id: UUID,
    reminder_in: ReminderUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    query = select(Reminder).where(
        Reminder.id == reminder_id,
        Reminder.user_id == current_user.id
    )
    result = await db.execute(query)
    reminder = result.scalar_one_or_none()
    
    if not reminder:
        raise HTTPException(status_code=404, detail="Reminder not found")
        
    update_data = reminder_in.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(reminder, key, value)
        
    await db.commit()
    await db.refresh(reminder)
    
    return reminder

@router.delete("/{reminder_id}")
async def delete_reminder(
    reminder_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    query = delete(Reminder).where(
        Reminder.id == reminder_id,
        Reminder.user_id == current_user.id
    )
    result = await db.execute(query)
    
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Reminder not found")
        
    await db.commit()
    return {"success": True, "message": "Reminder deleted"}
