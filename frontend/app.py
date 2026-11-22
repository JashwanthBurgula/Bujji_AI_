"""
Bujji AI OS — FastAPI Backend
Serves the web UI and exposes REST + WebSocket APIs for real-time interaction.
"""

import os
import sys
import json
import asyncio
import tempfile
from pathlib import Path
from typing import Optional

import psutil
import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request, File, UploadFile, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger
from pydantic import BaseModel

# ── Path setup so imports resolve from project root ────────────────────────
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# ── Optional lazy imports (graceful degradation) ────────────────────────────
try:
    from core.conversation import conversation_manager
    CONVERSATION_READY = True
except Exception as e:
    logger.warning(f"ConversationManager not available: {e}")
    conversation_manager = None
    CONVERSATION_READY = False

try:
    from core.voice_input import voice_input
    VOICE_INPUT_READY = True
except Exception as e:
    logger.warning(f"VoiceInput not available: {e}")
    voice_input = None
    VOICE_INPUT_READY = False

try:
    from core.voice_output import voice_output
    VOICE_OUTPUT_READY = True
except Exception as e:
    logger.warning(f"VoiceOutput not available: {e}")
    voice_output = None
    VOICE_OUTPUT_READY = False

try:
    from core.wake_word import wake_word_detector
    WAKE_WORD_READY = True
except Exception as e:
    logger.warning(f"WakeWordDetector not available: {e}")
    wake_word_detector = None
    WAKE_WORD_READY = False

try:
    from database.setup_db import get_db
    DB_READY = True
except Exception as e:
    logger.warning(f"Database not available: {e}")
    DB_READY = False

try:
    from voice.clone_voice import voice_cloner
    VOICE_CLONE_READY = True
except Exception as e:
    logger.warning(f"VoiceCloner not available: {e}")
    voice_cloner = None
    VOICE_CLONE_READY = False

try:
    from core.llm_engine import llm
    LLM_READY = True
except Exception as e:
    logger.warning(f"LLM engine not available: {e}")
    llm = None
    LLM_READY = False

# ── FastAPI App ─────────────────────────────────────────────────────────────
app = FastAPI(title="Bujji AI OS", version="1.0.0", description="Personal AI Operating System")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Directory setup ─────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"
TEMPLATES_DIR = BASE_DIR / "templates"
AUDIO_DIR = BASE_DIR / "audio"
VOICE_SAMPLES_DIR = PROJECT_ROOT / "voice" / "samples"

for d in [STATIC_DIR, TEMPLATES_DIR, AUDIO_DIR, VOICE_SAMPLES_DIR]:
    d.mkdir(parents=True, exist_ok=True)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/audio", StaticFiles(directory=str(AUDIO_DIR)), name="audio")
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

# ── Request Models ──────────────────────────────────────────────────────────
class ChatRequest(BaseModel):
    message: str
    language: str = "auto"

class NoteRequest(BaseModel):
    title: str
    content: str
    tags: Optional[list] = []

class ReminderRequest(BaseModel):
    title: str
    message: str
    due_time: str  # ISO format: "2026-07-24T08:00:00"

# ── Startup ─────────────────────────────────────────────────────────────────
@app.on_event("startup")
async def startup_event():
    logger.info("Bujji FastAPI backend starting up...")
    logger.info(f"Conversation: {CONVERSATION_READY} | LLM: {LLM_READY} | Voice: {VOICE_OUTPUT_READY}")

# ── Pages ───────────────────────────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
async def get_index(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})

# ── API: Status ─────────────────────────────────────────────────────────────
@app.get("/api/status")
async def get_status():
    ollama_ok = False
    if llm:
        try:
            ollama_ok = llm.is_available()
        except Exception:
            pass

    voice_sample = False
    if voice_cloner:
        try:
            voice_sample = bool(voice_cloner.get_voice_sample_path())
        except Exception:
            pass

    return {
        "status": "online",
        "ollama_connected": ollama_ok,
        "voice_input_ready": VOICE_INPUT_READY,
        "voice_output_ready": VOICE_OUTPUT_READY,
        "wake_word_active": WAKE_WORD_READY,
        "mother_voice_loaded": voice_sample,
        "conversation_ready": CONVERSATION_READY,
        "version": "1.0.0"
    }

# ── API: Chat ───────────────────────────────────────────────────────────────
@app.post("/api/chat")
async def api_chat(request: ChatRequest):
    if not conversation_manager:
        raise HTTPException(status_code=503, detail="Conversation engine not ready")

    try:
        response_text = conversation_manager.process(request.message, source="web")

        # Optionally generate audio
        audio_url = ""
        if voice_output and VOICE_OUTPUT_READY:
            try:
                audio_filename = f"response_{hash(response_text) % 100000}.wav"
                audio_path = str(AUDIO_DIR / audio_filename)
                lang = request.language if request.language != "auto" else "en"
                voice_output.save_audio(response_text, audio_path, language=lang)
                audio_url = f"/audio/{audio_filename}"
            except Exception as e:
                logger.warning(f"Audio generation failed: {e}")

        return {
            "response": response_text,
            "language": request.language,
            "audio_url": audio_url
        }
    except Exception as e:
        logger.error(f"Chat error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# ── API: Voice Control ──────────────────────────────────────────────────────
@app.post("/api/voice/start")
async def start_voice():
    if voice_input and VOICE_INPUT_READY:
        logger.info("Voice listening requested via API")
        return {"status": "listening", "ready": True}
    return {"status": "unavailable", "ready": False}

@app.post("/api/voice/stop")
async def stop_voice():
    if voice_input and VOICE_INPUT_READY:
        voice_input.stop_listening()
        return {"status": "stopped"}
    return {"status": "unavailable"}

@app.post("/api/voice/upload-sample")
async def upload_voice_sample(file: UploadFile = File(...)):
    """Upload mother's voice sample for cloning."""
    file_path = VOICE_SAMPLES_DIR / "mother_voice.wav"
    try:
        content = await file.read()
        with open(file_path, "wb") as f:
            f.write(content)

        if voice_cloner:
            success = voice_cloner.clone_voice_from_sample(str(file_path))
            # Reload in voice_output
            if success and voice_output:
                voice_output.load_voice_sample(str(file_path))
            return {"success": success, "message": "Voice sample uploaded and cloning applied!" if success else "Uploaded but cloning failed."}
        return {"success": True, "message": "Voice sample saved. Restart Bujji to apply."}
    except Exception as e:
        logger.error(f"Voice upload error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# ── API: Memory ─────────────────────────────────────────────────────────────
@app.get("/api/memory/recent")
async def get_recent_memory():
    if not DB_READY:
        return {"memories": []}
    try:
        conn = get_db()
        cursor = conn.execute(
            "SELECT id, timestamp, category, key, value, importance FROM memories ORDER BY timestamp DESC LIMIT 20"
        )
        rows = cursor.fetchall()
        conn.close()
        memories = [{"id": r[0], "time": r[1], "category": r[2], "key": r[3], "value": r[4], "importance": r[5]} for r in rows]
        return {"memories": memories}
    except Exception as e:
        logger.error(f"Memory fetch error: {e}")
        return {"memories": []}

# ── API: Notes ──────────────────────────────────────────────────────────────
@app.get("/api/notes")
async def get_notes():
    if not DB_READY:
        return {"notes": []}
    try:
        conn = get_db()
        cursor = conn.execute("SELECT id, timestamp, title, content, tags, pinned FROM notes ORDER BY pinned DESC, timestamp DESC")
        rows = cursor.fetchall()
        conn.close()
        notes = [{"id": r[0], "time": r[1], "title": r[2], "content": r[3], "tags": r[4], "pinned": bool(r[5])} for r in rows]
        return {"notes": notes}
    except Exception as e:
        logger.error(f"Notes fetch error: {e}")
        return {"notes": []}

@app.post("/api/notes")
async def create_note(request: NoteRequest):
    if not DB_READY:
        raise HTTPException(status_code=503, detail="Database not ready")
    try:
        import datetime
        conn = get_db()
        conn.execute(
            "INSERT INTO notes (timestamp, title, content, tags, pinned) VALUES (?, ?, ?, ?, ?)",
            (datetime.datetime.now().isoformat(), request.title, request.content, ",".join(request.tags or []), 0)
        )
        conn.commit()
        conn.close()
        return {"status": "created", "title": request.title}
    except Exception as e:
        logger.error(f"Note creation error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# ── API: Reminders ──────────────────────────────────────────────────────────
@app.get("/api/reminders")
async def get_reminders():
    if not DB_READY:
        return {"reminders": []}
    try:
        import datetime
        now = datetime.datetime.now().isoformat()
        conn = get_db()
        cursor = conn.execute(
            "SELECT id, due_time, title, message, completed FROM reminders WHERE completed=0 AND due_time >= ? ORDER BY due_time ASC LIMIT 20",
            (now,)
        )
        rows = cursor.fetchall()
        conn.close()
        reminders = [{"id": r[0], "due_time": r[1], "title": r[2], "message": r[3], "completed": bool(r[4])} for r in rows]
        return {"reminders": reminders}
    except Exception as e:
        logger.error(f"Reminders fetch error: {e}")
        return {"reminders": []}

@app.post("/api/reminders")
async def create_reminder(request: ReminderRequest):
    if not DB_READY:
        raise HTTPException(status_code=503, detail="Database not ready")
    try:
        import datetime
        conn = get_db()
        conn.execute(
            "INSERT INTO reminders (timestamp, due_time, title, message, completed) VALUES (?, ?, ?, ?, ?)",
            (datetime.datetime.now().isoformat(), request.due_time, request.title, request.message, 0)
        )
        conn.commit()
        conn.close()
        return {"status": "created", "title": request.title}
    except Exception as e:
        logger.error(f"Reminder creation error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# ── API: System Info ────────────────────────────────────────────────────────
@app.get("/api/system/info")
async def get_system_info():
    cpu = psutil.cpu_percent(interval=0.1)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")

    ollama_ok = False
    if llm:
        try:
            ollama_ok = llm.is_available()
        except Exception:
            pass

    return {
        "cpu_percent": cpu,
        "ram_percent": mem.percent,
        "ram_used_gb": round(mem.used / 1e9, 1),
        "ram_total_gb": round(mem.total / 1e9, 1),
        "disk_percent": disk.percent,
        "ollama_status": "Online" if ollama_ok else "Offline",
        "voice_status": "Ready" if VOICE_OUTPUT_READY else "Loading",
        "wake_word_status": "Active" if WAKE_WORD_READY else "Inactive",
    }

# ── WebSocket: Chat ─────────────────────────────────────────────────────────
@app.websocket("/ws/chat")
async def websocket_chat(websocket: WebSocket):
    await websocket.accept()
    logger.info("WebSocket chat client connected")
    try:
        while True:
            data = await websocket.receive_text()
            try:
                payload = json.loads(data)
                user_message = payload.get("message", data)
                language = payload.get("language", "auto")
            except json.JSONDecodeError:
                user_message = data
                language = "auto"

            logger.info(f"WS Chat: {user_message}")

            # Acknowledge receipt
            await websocket.send_json({"type": "thinking", "content": ""})

            # Process through Bujji brain
            if conversation_manager:
                try:
                    loop = asyncio.get_event_loop()
                    response = await loop.run_in_executor(
                        None, conversation_manager.process, user_message, "web"
                    )
                except Exception as e:
                    response = f"Sorry Jashwanth, I encountered an error: {str(e)}"
            else:
                response = "Bujji's brain is still loading. Please wait a moment!"

            await websocket.send_json({
                "type": "message",
                "content": response,
                "sender": "bujji",
                "language": language
            })

            # Speak it out too
            if voice_output and VOICE_OUTPUT_READY:
                try:
                    lang = "te" if language == "te" else "en"
                    loop = asyncio.get_event_loop()
                    await loop.run_in_executor(None, voice_output.speak_async, response, lang)
                except Exception as e:
                    logger.warning(f"Voice output error: {e}")

    except WebSocketDisconnect:
        logger.info("Chat WebSocket client disconnected")
    except Exception as e:
        logger.error(f"WebSocket error: {e}")

# ── WebSocket: Voice ────────────────────────────────────────────────────────
@app.websocket("/ws/voice")
async def websocket_voice(websocket: WebSocket):
    await websocket.accept()
    logger.info("WebSocket voice client connected")
    try:
        while True:
            data = await websocket.receive_bytes()
            if not data:
                continue

            # Save audio chunk to temp file and transcribe
            if voice_input and VOICE_INPUT_READY:
                try:
                    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                        tmp.write(data)
                        tmp_path = tmp.name

                    loop = asyncio.get_event_loop()
                    result = await loop.run_in_executor(None, voice_input.transcribe_file, tmp_path)
                    os.unlink(tmp_path)

                    if result and result.get("text"):
                        await websocket.send_json({
                            "type": "transcription",
                            "text": result["text"],
                            "language": result.get("language", "en")
                        })
                except Exception as e:
                    logger.error(f"Voice transcription error: {e}")
    except WebSocketDisconnect:
        logger.info("Voice WebSocket client disconnected")
    except Exception as e:
        logger.error(f"Voice WebSocket error: {e}")

if __name__ == "__main__":
    uvicorn.run("app:app", host="0.0.0.0", port=8000, reload=True)
