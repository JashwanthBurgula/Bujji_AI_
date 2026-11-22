from fastapi import APIRouter, Depends, HTTPException, Header, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel
from database.session import get_db
from database.models import User, Preference
from api.auth import (
    verify_password, create_access_token, create_refresh_token,
    get_current_user, hash_password, verify_token
)
from config.settings import settings
import uuid

router = APIRouter()

class LoginRequest(BaseModel):
    username: str
    password: str

class RefreshRequest(BaseModel):
    refresh_token: str

class RegisterRequest(BaseModel):
    username: str
    name: str
    password: str
    language: str = 'en'

class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str

@router.post('/login')
async def login(req: LoginRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.username == req.username))
    user = result.scalars().first()
    if not user or not verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid username or password")
    
    if not user.is_active:
        raise HTTPException(status_code=401, detail="Inactive user")

    access_token = create_access_token(str(user.id), user.username)
    refresh_token = create_refresh_token(str(user.id), user.username)
    
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "user": {
            "id": str(user.id),
            "name": user.name,
            "username": user.username,
            "language": user.language
        }
    }

@router.post('/refresh')
async def refresh(req: RefreshRequest):
    try:
        token_data = verify_token(req.refresh_token)
        access_token = create_access_token(token_data.user_id, token_data.username)
        return {"access_token": access_token, "token_type": "bearer"}
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid refresh token")

@router.post('/logout')
async def logout():
    return {"message": "Logged out"}

@router.get('/me')
async def get_me(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Preference).where(Preference.user_id == current_user.id))
    prefs = result.scalars().first()
    return {
        "user": {
            "id": str(current_user.id),
            "name": current_user.name,
            "username": current_user.username,
            "language": current_user.language
        },
        "preferences": {
            "theme": prefs.theme if prefs else "dark",
            "wake_word": prefs.wake_word if prefs else "bujji"
        }
    }

@router.post('/register')
async def register(req: RegisterRequest, x_admin_key: str = Header(None), db: AsyncSession = Depends(get_db)):
    try:
        from backend.security.permissions import validate_auth_secrets
    except ImportError:
        from security.permissions import validate_auth_secrets
    validate_auth_secrets(settings)
    if x_admin_key != settings.ADMIN_SECRET_KEY:
        raise HTTPException(status_code=403, detail="Invalid admin key")
    
    result = await db.execute(select(User).where(User.username == req.username))
    if result.scalars().first():
        raise HTTPException(status_code=400, detail="Username already exists")

    new_user = User(
        username=req.username,
        name=req.name,
        password_hash=hash_password(req.password),
        language=req.language
    )
    db.add(new_user)
    await db.flush()

    new_pref = Preference(user_id=new_user.id, language=req.language)
    db.add(new_pref)
    await db.commit()

    return {"message": "User created successfully", "user_id": str(new_user.id)}

@router.put('/password')
async def change_password(req: PasswordChangeRequest, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if not verify_password(req.current_password, current_user.password_hash):
        raise HTTPException(status_code=400, detail="Incorrect current password")
    
    current_user.password_hash = hash_password(req.new_password)
    db.add(current_user)
    await db.commit()
    return {"message": "Password updated successfully"}
