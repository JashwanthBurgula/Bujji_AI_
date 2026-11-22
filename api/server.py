"""
Bujji AI Platform — API Server v2.0
"""
import sys
from pathlib import Path
import os

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware  
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from loguru import logger

# Import routers
from api.routes import auth, chat, voice, memory, notes, reminders, tasks, system
from database.session import create_tables
from config.settings import settings

app = FastAPI(
    title='Bujji AI Platform',
    version='2.0.0'
)

# CORS configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=['*'],
    allow_credentials=True,
    allow_methods=['*'],
    allow_headers=['*'],
)

# Mount routers
app.include_router(auth.router, prefix="/api/v1/auth", tags=["auth"])
app.include_router(chat.router, prefix="/api/v1/chat", tags=["chat"])
app.include_router(voice.router, prefix="/api/v1/voice", tags=["voice"])
app.include_router(memory.router, prefix="/api/v1/memory", tags=["memory"])
app.include_router(notes.router, prefix="/api/v1/notes", tags=["notes"])
app.include_router(reminders.router, prefix="/api/v1/reminders", tags=["reminders"])
app.include_router(tasks.router, prefix="/api/v1/tasks", tags=["tasks"])
app.include_router(system.router, prefix="/api/v1/system", tags=["system"])

# WebSocket router for chat is mounted within chat router, but we can also alias it
# The prompt specified: WebSocket at `/ws/v1/chat` -> delegates to chat websocket handler
# The chat router has `@router.websocket("/ws")`. 
# Let's add it directly or ensure the path is correct. 
# In chat.py it's /ws, so mounted under /api/v1/chat it would be /api/v1/chat/ws.
# But let's add an alias if needed.
app.include_router(chat.router, prefix="/ws/v1/chat", tags=["ws"])

@app.on_event("startup")
async def startup_event():
    logger.info("Starting up Bujji AI Platform API Server v2.0")
    try:
        from backend.security.permissions import validate_auth_secrets
    except ImportError:
        from security.permissions import validate_auth_secrets
    validate_auth_secrets(settings)
    await create_tables()
    logger.info("Database tables verified")

# Serve static files
clients_web_path = PROJECT_ROOT / "clients" / "web"

if os.path.exists(clients_web_path) and os.path.isdir(clients_web_path):
    app.mount("/", StaticFiles(directory=str(clients_web_path), html=True), name="web")
    
    # Optional fallback for SPA routing
    @app.exception_handler(404)
    async def custom_404_handler(request, __):
        index_path = clients_web_path / "index.html"
        if index_path.exists():
            return FileResponse(index_path)
        return JSONResponse({"status": "Bujji API Server v2.0 running", "web_client": "Missing index.html"}, status_code=404)
else:
    @app.get("/")
    async def root():
        return {"message": "Bujji API Server v2.0 running", "web_client": "Not built or mounted"}
