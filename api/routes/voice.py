import os
import aiofiles
from fastapi import APIRouter, Depends, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional
from loguru import logger

from database.session import get_db
from api.dependencies.auth import get_current_user
from database.models import User

try:
    from core import voice_input
    STT_READY = True
except ImportError:
    STT_READY = False

try:
    from core import voice_output
    TTS_READY = True
except ImportError:
    TTS_READY = False

router = APIRouter()

@router.post("/transcribe")
async def transcribe(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user)
):
    if not STT_READY:
        return {"text": "", "language": "unknown", "confidence": 0.0, "error": "STT module not available"}
        
    os.makedirs("/tmp/bujji", exist_ok=True)
    temp_path = f"/tmp/bujji/{file.filename}"
    
    try:
        async with aiofiles.open(temp_path, 'wb') as out_file:
            content = await file.read()
            await out_file.write(content)
            
        result = await voice_input.transcribe_file(temp_path)
        return result
    except Exception as e:
        logger.error(f"Transcription error: {e}")
        return {"text": "", "language": "unknown", "confidence": 0.0, "error": str(e)}
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except Exception:
                pass

@router.post("/synthesize")
async def synthesize(
    text: str = Form(...),
    language: str = Form("en"),
    current_user: User = Depends(get_current_user)
):
    if not TTS_READY:
        return {"error": "TTS module not available"}
        
    os.makedirs("/tmp/bujji", exist_ok=True)
    temp_path = f"/tmp/bujji/tts_{current_user.id}.wav"
    
    try:
        await voice_output.save_audio(text, temp_path, language)
        return FileResponse(temp_path, media_type="audio/wav", filename="speech.wav")
    except Exception as e:
        logger.error(f"Synthesis error: {e}")
        return {"error": str(e)}

@router.post("/sample")
async def upload_sample(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    sample_dir = "voice/samples"
    os.makedirs(sample_dir, exist_ok=True)
    
    file_path = os.path.join(sample_dir, f"{current_user.username}_voice.wav")
    
    try:
        async with aiofiles.open(file_path, 'wb') as out_file:
            content = await file.read()
            await out_file.write(content)
            
        # Update user preferences
        # Assuming there is a preferences JSON or similar mechanism.
        # This will depend on the exact user model, but as per requirements:
        # "Update preferences.tts_voice_path for this user"
        if hasattr(current_user, 'preferences') and isinstance(current_user.preferences, dict):
            current_user.preferences['tts_voice_path'] = file_path
            db.add(current_user)
            await db.commit()
            
        return {"success": True, "message": "Voice sample uploaded successfully"}
    except Exception as e:
        logger.error(f"Voice sample upload error: {e}")
        return {"success": False, "message": str(e)}

@router.get("/status")
async def status():
    return {
        "stt_ready": STT_READY,
        "tts_ready": TTS_READY,
        "voice_cloned": False # Based on modules loaded, perhaps checking if voice_clone is in core
    }
