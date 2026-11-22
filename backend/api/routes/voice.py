"""
api/routes/voice.py — WebSocket real-time voice endpoint.

Endpoint
--------
WS /ws/voice/{session_id}

Protocol (binary + text frames)
--------------------------------
CLIENT → SERVER:
  - Binary frame : raw PCM audio bytes (16-bit, mono, 16 kHz)
                   OR WAV file bytes (auto-detected by header)
  - Text frame   : JSON control message
                   {"cmd": "clear"}  → clear session memory
                   {"cmd": "ping"}   → server replies {"event":"pong"}

SERVER → CLIENT:
  - Text frame   : JSON status/reply (see WsTextFrame, WsStatusFrame in models.py)
  - Binary frame : WAV audio bytes of Bujji's reply (16-bit, mono, 22050 Hz)

Flow per audio frame:
  1. Receive binary audio
  2. Send {"event":"transcribing"} status
  3. Run STT in thread pool → text + lang
  4. If no speech / rejected → send {"event":"no_speech"}
  5. Run tool router in thread pool
  6. Resolve session memory + summarise overflow if needed
  7. Send {"event":"thinking"} status
  8. Run LLM in thread pool → reply
  9. Record turn in session memory
  10. Send {"event":"reply", "user_text":..., "reply":...} text frame
  11. Send {"event":"speaking"} status
  12. Run TTS in thread pool → WAV bytes
  13. Send WAV bytes as binary frame
  14. Send {"event":"ready"} status

Connection lifecycle:
  - Each WebSocket connection owns its session (keyed by session_id path param).
  - If session_id="new", a fresh session is created and its ID is sent back in
    the first status frame so the client can persist it.
  - Disconnections are handled gracefully; session memory persists in the store.
"""
from __future__ import annotations

import base64
import io
import json
import logging
import struct
import wave
from typing import Optional

import numpy as np
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool

from api.dependencies import (
    get_stt, get_llm, get_tts, get_speaker, get_summariser,
    get_or_create_session,
)
from tools import tool_router

logger = logging.getLogger(__name__)
router = APIRouter(tags=["voice"])


# ── WebSocket handler ────────────────────────────────────────────────────────

@router.websocket("/ws/voice/{session_id}")
async def voice_ws(websocket: WebSocket, session_id: str):
    """
    Real-time voice conversation over WebSocket.

    Connect with session_id="new" to start a fresh session.
    Reuse the returned session_id to resume the same conversation.
    """
    await websocket.accept()

    # Create or resume session
    sid, session = get_or_create_session(
        None if session_id == "new" else session_id
    )
    summariser = get_summariser()

    # Notify client of the session ID (important when session_id="new")
    await _send_status(websocket, "ready",
                       message=f"session_id={sid}",
                       session_id=sid)
    logger.info("WS voice: connected session=%s", sid)

    turn = session.turn_count

    try:
        while True:
            message = await websocket.receive()

            # ── Text control frames ──────────────────────────────────────
            if "text" in message:
                try:
                    ctrl = json.loads(message["text"])
                except Exception:
                    ctrl = {}
                cmd = ctrl.get("cmd", "")
                if cmd == "clear":
                    session.clear()
                    await _send_status(websocket, "ready",
                                       message="session cleared", session_id=sid)
                elif cmd == "ping":
                    await websocket.send_text(json.dumps({"event": "pong"}))
                continue

            # ── Binary audio frames ──────────────────────────────────────
            if "bytes" not in message:
                continue

            audio_bytes: bytes = message["bytes"]
            if not audio_bytes:
                continue

            await _send_status(websocket, "transcribing",
                                message="Processing audio...", session_id=sid)

            # Decode audio to numpy float32 16 kHz mono
            try:
                audio_np = _decode_audio(audio_bytes)
            except Exception as e:
                logger.warning("WS voice: audio decode error: %s", e)
                await _send_error(websocket, sid, f"Audio decode error: {e}")
                continue

            # ── STT ───────────────────────────────────────────────────────
            stt = get_stt()
            try:
                result = await run_in_threadpool(
                    stt.transcribe_numpy, audio_np, 16000
                )
            except Exception as e:
                logger.error("WS voice: STT error: %s", e)
                await _send_error(websocket, sid, f"STT error: {e}")
                continue

            if not result.accepted:
                await websocket.send_text(json.dumps({
                    "event":      "no_speech",
                    "session_id": sid,
                    "reason":     result.rejection_reason,
                }))
                continue

            text = result.text
            lang = result.language  # "en" or "te" — never "hi"

            # ── Tool routing ──────────────────────────────────────────────
            route = await run_in_threadpool(tool_router.route, text)
            tool_name:   Optional[str] = None
            tool_result: Optional[str] = None
            if route:
                tool_name, tool_result = route

            # ── Session memory ────────────────────────────────────────────
            if session.needs_summarisation() and summariser:
                raw     = session.get_overflow_turns_text()
                summary = await run_in_threadpool(summariser.summarise, raw)
                session.set_overflow_summary(summary)

            history       = session.get_history() or None
            extra_context = session.get_overflow_summary() or ""

            # ── LLM / Fast-path reply ─────────────────────────────────────────
            if tool_result:
                reply = tool_result
            else:
                await _send_status(websocket, "thinking",
                                    message="Generating reply...", session_id=sid)
                llm = get_llm()
                try:
                    reply = await run_in_threadpool(
                        llm.generate, text, history, extra_context,
                        None, None, lang
                    )
                except Exception as e:
                    logger.error("WS voice: LLM error: %s", e)
                    await _send_error(websocket, sid, f"LLM error: {e}")
                    continue

            # ── Record turn ───────────────────────────────────────────────
            session.add_turn(
                user_text=text,
                assistant_text=reply,
                language=lang,
                tool_name=tool_name,
            )
            turn = session.turn_count

            # ── Send text reply frame ─────────────────────────────────────
            await websocket.send_text(json.dumps({
                "event":       "reply",
                "session_id":  sid,
                "turn":        turn,
                "user_text":   text,
                "reply":       reply,
                "language":    lang,
                "tool_name":   tool_name,
                "tool_result": tool_result,
            }))

            # ── TTS ───────────────────────────────────────────────────────
            await _send_status(websocket, "speaking",
                                message="Generating audio...", session_id=sid)
            try:
                tts     = get_tts()
                speaker = get_speaker()
                wav_bytes = await run_in_threadpool(
                    tts.generate_speech, reply, lang, speaker
                )
                await websocket.send_bytes(wav_bytes)
            except Exception as e:
                logger.warning("WS voice: TTS error (%s) — audio skipped.", e)

            await _send_status(websocket, "ready",
                                message="", session_id=sid)
            logger.info(
                "WS voice: sid=%s turn=%d lang=%s tool=%s reply='%s...'",
                sid, turn, lang, tool_name or "none", reply[:60],
            )

    except WebSocketDisconnect:
        logger.info("WS voice: disconnected session=%s (turn=%d)", sid, turn)
    except Exception as e:
        logger.exception("WS voice: unexpected error session=%s: %s", sid, e)
        try:
            await _send_error(websocket, sid, str(e))
        except Exception:
            pass


# ── Helpers ──────────────────────────────────────────────────────────────────

async def _send_status(ws: WebSocket, event: str, message: str = "",
                        session_id: str = "") -> None:
    await ws.send_text(json.dumps({
        "event":      event,
        "session_id": session_id,
        "message":    message,
    }))


async def _send_error(ws: WebSocket, session_id: str, detail: str) -> None:
    await ws.send_text(json.dumps({
        "event":      "error",
        "session_id": session_id,
        "message":    detail,
    }))


def _decode_audio(data: bytes) -> np.ndarray:
    """
    Convert raw bytes to float32 numpy array at 16 kHz mono.

    Accepts:
      - WAV file bytes (header starts with b'RIFF')
      - Raw 16-bit little-endian PCM bytes (no header assumed at 16 kHz)
    """
    if data[:4] == b"RIFF":
        # WAV file
        buf = io.BytesIO(data)
        with wave.open(buf, "rb") as wf:
            n_channels  = wf.getnchannels()
            sample_rate = wf.getframerate()
            n_frames    = wf.getnframes()
            raw_pcm     = wf.readframes(n_frames)

        # Decode 16-bit PCM to float32
        pcm = np.frombuffer(raw_pcm, dtype=np.int16).astype(np.float32) / 32768.0

        # Stereo → mono
        if n_channels > 1:
            pcm = pcm.reshape(-1, n_channels).mean(axis=1)

        # Resample to 16 kHz if needed
        if sample_rate != 16000:
            try:
                import scipy.signal as ss
                pcm = ss.resample_poly(pcm,
                                       up=16000,
                                       down=sample_rate).astype(np.float32)
            except ImportError:
                pass  # scipy not available — caller handles mismatch

        return pcm

    else:
        # Raw 16-bit PCM (assumed 16 kHz mono)
        if len(data) % 2 != 0:
            data = data[:-1]
        return np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
