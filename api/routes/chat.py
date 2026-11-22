from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect, Query
from pydantic import BaseModel
from typing import List, Optional
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
import json
from loguru import logger

# Assuming these exist in the project
from database.session import get_db
from api.dependencies.auth import get_current_user, get_current_user_ws
from database.models import Conversation, User
from core.conversation import ConversationManager

router = APIRouter()

class ChatRequest(BaseModel):
    message: str
    language: str = 'auto'
    session_id: Optional[str] = None

class ChatResponse(BaseModel):
    response: str
    language: str
    session_id: str
    audio_url: str = ''

class HistoryItem(BaseModel):
    role: str
    content: str
    language: str
    created_at: datetime

@router.post("/", response_model=ChatResponse)
async def chat(
    request: ChatRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    manager = ConversationManager(user_id=current_user.id, user_name=getattr(current_user, 'name', getattr(current_user, 'username', str(current_user.id))), language=(request.language or 'en'), db_session=db)
    # process returns (assistant_text, detected_language, session_id)
    assistant_text, detected_lang, session_id = await manager.process(request.message, source='api')
    
    # Save to conversations table
    user_msg = Conversation(
        user_id=current_user.id,
        session_id=session_id,
        role='user',
        content=request.message,
        language=request.language
    )
    asst_msg = Conversation(
        user_id=current_user.id,
        session_id=session_id,
        role='assistant',
        content=assistant_text,
        language=detected_lang
    )
    db.add(user_msg)
    db.add(asst_msg)
    await db.commit()

    return ChatResponse(
        response=response_text,
        language=detected_lang,
        session_id=session_id,
        audio_url=''
    )

@router.get("/history", response_model=List[HistoryItem])
async def get_history(
    limit: int = 20,
    session_id: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    query = select(Conversation).where(Conversation.user_id == current_user.id)
    if session_id:
        query = query.where(Conversation.session_id == session_id)
        
    query = query.order_by(Conversation.created_at.desc()).limit(limit)
    result = await db.execute(query)
    conversations = result.scalars().all()
    
    return [
        HistoryItem(
            role=conv.role,
            content=conv.content,
            language=conv.language,
            created_at=conv.created_at
        ) for conv in reversed(conversations)
    ]

@router.delete("/session")
async def delete_session(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    query = delete(Conversation).where(
        Conversation.user_id == current_user.id,
        Conversation.session_id == session_id
    )
    await db.execute(query)
    await db.commit()
    return {"success": True, "message": "Session deleted"}

@router.websocket("/ws")
async def websocket_chat(
    websocket: WebSocket,
    token: str = Query(...),
    db: AsyncSession = Depends(get_db)
):
    try:
        current_user = await get_current_user_ws(token, db)
    except Exception as e:
        logger.error(f"WebSocket auth failed: {e}")
        await websocket.close(code=1008)
        return

    await websocket.accept()
    manager = ConversationManager(user_id=current_user.id, user_name=getattr(current_user, 'name', getattr(current_user, 'username', str(current_user.id))), language='en', db_session=db)
    
    try:
        while True:
            data = await websocket.receive_text()
            payload = json.loads(data)
            message = payload.get("message", "")
            language = payload.get("language", "auto")
            session_id = payload.get("session_id")
            
            await websocket.send_json({"type": "thinking"})
            
            assistant_text, detected_lang, new_session_id = await manager.process(message, source='ws')
            
            user_msg = Conversation(
                user_id=current_user.id,
                session_id=new_session_id,
                role='user',
                content=message,
                language=language
            )
            asst_msg = Conversation(
                user_id=current_user.id,
                session_id=new_session_id,
                role='assistant',
                content=assistant_text,
                language=detected_lang
            )
            db.add(user_msg)
            db.add(asst_msg)
            await db.commit()
            
            await websocket.send_json({
                "type": "message",
                "content": assistant_text,
                "language": detected_lang
            })
    except WebSocketDisconnect:
        logger.info(f"WebSocket disconnected for user {current_user.id}")
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
        await websocket.close(code=1011)
