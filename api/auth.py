from __future__ import annotations
from datetime import datetime, timedelta

try:
    from jose import JWTError, jwt
except ImportError:
    jwt = None  # type: ignore

    class JWTError(Exception):  # type: ignore
        pass

try:
    from passlib.context import CryptContext
    pwd_context = CryptContext(schemes=['bcrypt'], deprecated='auto')
except ImportError:
    pwd_context = None  # type: ignore

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from config.settings import settings
try:
    from database.session import get_db
    from database.models import User
except Exception:
    async def get_db():  # type: ignore
        raise RuntimeError("database driver is not installed")

    class User:  # type: ignore
        pass
from pydantic import BaseModel
import uuid

security = HTTPBearer()

class TokenData(BaseModel):
    user_id: str
    username: str

def hash_password(password: str) -> str:
    if pwd_context is None:
        raise RuntimeError("passlib is required for password hashing")
    return pwd_context.hash(password)

def verify_password(plain: str, hashed: str) -> bool:
    if pwd_context is None:
        raise RuntimeError("passlib is required for password verification")
    return pwd_context.verify(plain, hashed)

def _ensure_auth_secrets_validated() -> None:
    try:
        from backend.security.permissions import validate_auth_secrets
    except ImportError:
        from security.permissions import validate_auth_secrets
    validate_auth_secrets(settings)


def create_access_token(user_id: str, username: str) -> str:
    _ensure_auth_secrets_validated()
    expire = datetime.utcnow() + timedelta(minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode = {"sub": str(user_id), "username": username, "exp": expire}
    return jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token(user_id: str, username: str) -> str:
    _ensure_auth_secrets_validated()
    expire = datetime.utcnow() + timedelta(days=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS)
    to_encode = {"sub": str(user_id), "username": username, "exp": expire, "type": "refresh"}
    return jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def verify_token(token: str) -> TokenData:
    _ensure_auth_secrets_validated()
    try:
        payload = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
        user_id: str = payload.get("sub")
        username: str = payload.get("username")
        if user_id is None or username is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
        return TokenData(user_id=user_id, username=username)
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

async def get_current_user(credentials: HTTPAuthorizationCredentials = Depends(security), db: AsyncSession = Depends(get_db)) -> User:
    token_data = verify_token(credentials.credentials)
    result = await db.execute(select(User).where(User.id == uuid.UUID(token_data.user_id)))
    user = result.scalars().first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Inactive user")
    return user

async def get_current_user_optional(credentials: HTTPAuthorizationCredentials = Depends(security), db: AsyncSession = Depends(get_db)) -> User | None:
    try:
        return await get_current_user(credentials, db)
    except HTTPException:
        return None
