from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from typing import List, Optional
from datetime import datetime
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete

from database.session import get_db
from api.dependencies.auth import get_current_user
from database.models import User, Task

router = APIRouter()

class TaskCreate(BaseModel):
    title: str
    description: str = ''
    priority: int = 3
    due_date: Optional[datetime] = None
    project: str = ''

class TaskUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    priority: Optional[int] = None
    status: Optional[str] = None
    due_date: Optional[datetime] = None
    project: Optional[str] = None

class TaskItem(BaseModel):
    id: UUID
    title: str
    description: str
    priority: int
    status: str
    due_date: Optional[datetime]
    project: str
    created_at: datetime

@router.get("/", response_model=List[TaskItem])
async def list_tasks(
    status: str = Query("pending"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    query = select(Task).where(
        Task.user_id == current_user.id
    )
    if status:
        query = query.where(Task.status == status)
        
    query = query.order_by(Task.priority.desc(), Task.due_date.asc())
    
    result = await db.execute(query)
    return result.scalars().all()

@router.get("/{task_id}", response_model=TaskItem)
async def get_task(
    task_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    query = select(Task).where(
        Task.id == task_id,
        Task.user_id == current_user.id
    )
    result = await db.execute(query)
    task = result.scalar_one_or_none()
    
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
        
    return task

@router.post("/", response_model=TaskItem)
async def create_task(
    task_in: TaskCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    new_task = Task(
        user_id=current_user.id,
        title=task_in.title,
        description=task_in.description,
        priority=task_in.priority,
        status="pending",
        due_date=task_in.due_date,
        project=task_in.project
    )
    
    db.add(new_task)
    await db.commit()
    await db.refresh(new_task)
    
    return new_task

@router.put("/{task_id}", response_model=TaskItem)
async def update_task(
    task_id: UUID,
    task_in: TaskUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    query = select(Task).where(
        Task.id == task_id,
        Task.user_id == current_user.id
    )
    result = await db.execute(query)
    task = result.scalar_one_or_none()
    
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
        
    update_data = task_in.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(task, key, value)
        
    await db.commit()
    await db.refresh(task)
    
    return task

@router.delete("/{task_id}")
async def delete_task(
    task_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    query = delete(Task).where(
        Task.id == task_id,
        Task.user_id == current_user.id
    )
    result = await db.execute(query)
    
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Task not found")
        
    await db.commit()
    return {"success": True, "message": "Task deleted"}
