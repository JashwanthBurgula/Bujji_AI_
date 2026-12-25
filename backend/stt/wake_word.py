"""
stt/wake_word.py -- Wake word detection infrastructure.

Three operating modes (selected by BUJJI_TRIGGER_MODE in .env):

  MODE 1 — HOTKEY (default for Phase 3)
    A global keyboard shortcut wakes Bujji. No model download needed.
    Default key: Ctrl+B. Configurable via BUJJI_HOTKEY env var.
    Works anywhere: at the keyboard, terminal, IDE, browser.
    This is the production mode until the custom "Bujji" ONNX model is
    trained in Phase 8.

  MODE 2 — OPENWAKEWORD (Phase 8+, requires custom ONNX model)
    Continuously listens on the microphone using openwakeword.
    Loads any *.onnx model from models/wake_word/.
    Phase 8 drops the custom "Bujji.onnx" here and this mode activates.
    Detection threshold configurable via BUJJI_WW_THRESHOLD (default 0.5).

  MODE 3 — ENTER (Phase 1/2 fallback, always available)
    Press Enter to trigger. Used for debugging and environments where
    neither a keyboard shortcut nor a microphone-always-on mode is desired.

Architecture:
  WakeWordDetector.wait_for_trigger() blocks until the configured trigger
  fires. It returns True when triggered. The rest of the pipeline
  (SilenceBasedRecorder → WhisperSTT → LLM → TTS) is identical regardless
  of which mode triggered.

  WakeWordDetector.start_background_listener() runs the detector in a
  daemon thread that calls a provided callback when triggered. Used by
  voice_loop.py for the always-listening architecture.
"""

from __future__ import annotations

import logging
import os
import queue
import threading
import time
from enum import Enum, auto
from pathlib import Path
from typing import Callable, Optional

import numpy as np

import env_setup  # noqa: F401

logger = logging.getLogger(__name__)

CHUNK_SAMPLES    = 1280    # 80ms at 16kHz (openwakeword requirement)
SAMPLE_RATE      = 16000
WW_THRESHOLD_DEFAULT = 0.5


class TriggerMode(Enum):
    HOTKEY       = auto()
    OPENWAKEWORD = auto()
    ENTER        = auto()
    VOSK         = auto()


def _detect_mode() -> TriggerMode:
    """Select trigger mode from env var or auto-detect based on available resources."""
    mode_str = os.environ.get("BUJJI_TRIGGER_MODE", "").lower()
    if mode_str == "vosk":
        return TriggerMode.VOSK
    if mode_str == "openwakeword":
        return TriggerMode.OPENWAKEWORD
    if mode_str == "enter":
        return TriggerMode.ENTER
    # Default: hotkey (works immediately, no model required)
    return TriggerMode.HOTKEY


def _find_wakeword_models() -> list[Path]:
    """Return list of .onnx or .tflite models in models/wake_word/."""
    ww_dir = env_setup.MODELS_DIR / "wake_word"
    ww_dir.mkdir(parents=True, exist_ok=True)
    models = list(ww_dir.glob("*.onnx")) + list(ww_dir.glob("*.tflite"))
    return models


# ---------------------------------------------------------------------------
# Hotkey trigger
# ---------------------------------------------------------------------------

class _HotkeyTrigger:
    """
    Global keyboard hotkey that triggers Bujji.

    Default: Ctrl+B. Set BUJJI_HOTKEY in .env to change.
    Examples: 'ctrl+b', 'ctrl+shift+space', 'f9'

    Uses pynput for cross-platform global hotkey detection.
    """

    def __init__(self, hotkey_str: str = "ctrl+b"):
        self._hotkey_str  = hotkey_str
        self._event       = threading.Event()
        self._listener    = None
        self._callback: Optional[Callable] = None

    def _on_activate(self):
        logger.info("Hotkey '%s' activated", self._hotkey_str)
        if self._callback:
            self._callback()
        self._event.set()

    def start(self, callback: Optional[Callable] = None):
        """Start global hotkey listener in background thread."""
        self._callback = callback
        try:
            from pynput import keyboard
            print("HOTKEY =", repr(self._hotkey_str))
            # Parse hotkey string into pynput format
            hotkey_str = self._hotkey_str.replace("ctrl", "<ctrl>")

            hotkey = keyboard.HotKey(
            keyboard.HotKey.parse(hotkey_str),
            self._on_activate,
            )

            def _on_press(key):
                try:
                    hotkey.press(self._listener.canonical(key))
                except Exception:
                    pass

            def _on_release(key):
                try:
                    hotkey.release(self._listener.canonical(key))
                except Exception:
                    pass

            self._listener = keyboard.Listener(
                on_press=_on_press,
                on_release=_on_release,
            )
            self._listener.start()
            logger.info(
                "Hotkey trigger active: press %s to wake Bujji", self._hotkey_str
            )
        except ImportError:
            logger.error(
                "pynput not installed. Run: pip install pynput. "
                "Falling back to Enter-based trigger."
            )
            raise

    def wait(self, timeout: Optional[float] = None) -> bool:
        """Block until hotkey pressed. Returns True if triggered."""
        self._event.clear()
        triggered = self._event.wait(timeout=timeout)
        return triggered

    def stop(self):
        if self._listener:
            self._listener.stop()


# ---------------------------------------------------------------------------
# OpenWakeWord trigger
# ---------------------------------------------------------------------------

class _OpenWakeWordTrigger:
    """
    Always-on microphone listener using openwakeword.

    Requires: pip install openwakeword
    Requires: at least one *.onnx model in models/wake_word/

    Phase 8 drops Bujji.onnx here. Until then, any .onnx model works
    (or this class falls back gracefully to hotkey mode).

    Detection threshold: BUJJI_WW_THRESHOLD env var (default 0.5).
    Higher = fewer false positives, lower = more sensitive.
    """

    def __init__(
        self,
        model_paths: list[Path],
        threshold: float = WW_THRESHOLD_DEFAULT,
        device:    Optional[int | str] = None,
    ):
        self._model_paths = model_paths
        self._threshold   = threshold
        self._device      = device
        self._event       = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._running     = False
        self._callback:   Optional[Callable] = None
        self._model       = None

        self._load_model()

    def _load_model(self):
        try:
            from openwakeword.model import Model  # noqa: PLC0415
            paths_str = [str(p) for p in self._model_paths]
            self._model = Model(
                wakeword_models=paths_str,
                inference_framework="onnx",
            )
            logger.info(
                "OpenWakeWord model(s) loaded: %s (threshold=%.2f)",
                [p.name for p in self._model_paths],
                self._threshold,
            )
        except ImportError:
            raise ImportError(
                "openwakeword not installed. Run: pip install openwakeword"
            )
        except Exception as e:
            raise RuntimeError(f"Failed to load wake word model: {e}") from e

    def start(self, callback: Optional[Callable] = None):
        """Start the always-listening thread."""
        import sounddevice as sd

        self._callback = callback
        self._running  = True
        self._thread   = threading.Thread(
            target=self._listen_loop, daemon=True, name="wakeword-listener"
        )
        self._thread.start()
        model_names = [p.stem for p in self._model_paths]
        logger.info("OpenWakeWord listening for: %s", model_names)

    def _listen_loop(self):
        import sounddevice as sd

        audio_queue: queue.Queue = queue.Queue()

        def _callback(indata, frames, time_info, status):
            audio_queue.put(indata.copy())

        with sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=CHUNK_SAMPLES,
            device=self._device,
            callback=_callback,
        ):
            while self._running:
                try:
                    chunk = audio_queue.get(timeout=0.5)
                except queue.Empty:
                    continue

                frame = chunk.flatten()
                predictions = self._model.predict(frame)

                for ww_name, score in predictions.items():
                    if score >= self._threshold:
                        logger.info(
                            "Wake word '%s' detected (score=%.3f)", ww_name, score
                        )
                        self._model.reset()   # reset internal state
                        if self._callback:
                            self._callback()
                        self._event.set()
                        # Brief pause to avoid double-trigger
                        time.sleep(0.5)
                        break

    def wait(self, timeout: Optional[float] = None) -> bool:
        self._event.clear()
        return self._event.wait(timeout=timeout)

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=2.0)


# ---------------------------------------------------------------------------
# Enter trigger (debug/fallback)
# ---------------------------------------------------------------------------

class _EnterTrigger:
    def __init__(self):
        self._event    = threading.Event()
        self._thread:  Optional[threading.Thread] = None
        self._running  = False
        self._callback: Optional[Callable] = None

    def start(self, callback: Optional[Callable] = None):
        self._callback = callback
        self._running  = True
        self._thread   = threading.Thread(
            target=self._wait_loop, daemon=True, name="enter-trigger"
        )
        self._thread.start()
        logger.info("Enter trigger active: press ENTER to wake Bujji")

    def _wait_loop(self):
        while self._running:
            input()
            logger.info("Enter key pressed")
            if self._callback:
                self._callback()
            self._event.set()

    def wait(self, timeout: Optional[float] = None) -> bool:
        self._event.clear()
        return self._event.wait(timeout=timeout)

    def stop(self):
        self._running = False


# ---------------------------------------------------------------------------
# WakeWordDetector (public API)
# ---------------------------------------------------------------------------

class WakeWordDetector:
    """
    Public-facing wake word detector.

    Automatically selects trigger mode based on BUJJI_TRIGGER_MODE env var
    and available resources (models, pynput).

    Usage in voice_loop.py:
        wwd = WakeWordDetector()
        wwd.start()
        while True:
            print("Listening...")
            wwd.wait_for_trigger()
            # ... record + transcribe + respond ...
    """

    def __init__(
        self,
        mode:      Optional[TriggerMode] = None,
        hotkey:    Optional[str]         = None,
        threshold: float                 = WW_THRESHOLD_DEFAULT,
        device:    Optional[int | str]   = None,
    ):
        self._mode      = mode or _detect_mode()
        self._hotkey    = hotkey or os.environ.get("BUJJI_HOTKEY", "ctrl+b")
        self._threshold = float(os.environ.get("BUJJI_WW_THRESHOLD", str(threshold)))
        self._device    = device
        self._trigger   = None
        self._active    = False

        self._resolve_trigger()

    def _resolve_trigger(self):
        """Build the concrete trigger, with automatic fallback chain."""
        if self._mode == TriggerMode.VOSK:
            try:
                from wake import VoskWakeEngine
                self._trigger = VoskWakeEngine(device=self._device)
                return
            except Exception as e:
                logger.warning("Vosk wake engine failed (%s). Falling back to hotkey.", e)
                self._mode = TriggerMode.HOTKEY

        if self._mode == TriggerMode.OPENWAKEWORD:
            models = _find_wakeword_models()
            if not models:
                logger.warning(
                    "OPENWAKEWORD mode requested but no .onnx models found in %s. "
                    "Falling back to hotkey mode. "
                    "Phase 8 will place Bujji.onnx here.",
                    env_setup.MODELS_DIR / "wake_word",
                )
                self._mode = TriggerMode.HOTKEY
            else:
                try:
                    self._trigger = _OpenWakeWordTrigger(
                        model_paths=models,
                        threshold=self._threshold,
                        device=self._device,
                    )
                    return
                except (ImportError, RuntimeError) as e:
                    logger.warning("OpenWakeWord failed (%s). Falling back to hotkey.", e)
                    self._mode = TriggerMode.HOTKEY

        if self._mode == TriggerMode.HOTKEY:
            try:
                self._trigger = _HotkeyTrigger(self._hotkey)
                return
            except ImportError:
                logger.warning("pynput not available. Falling back to Enter mode.")
                self._mode = TriggerMode.ENTER

        # Final fallback
        self._trigger = _EnterTrigger()
        self._mode    = TriggerMode.ENTER

    def start(self, on_trigger: Optional[Callable] = None):
        """
        Activate the wake word listener in the background.
        on_trigger: optional callback called whenever wake word fires.
        """
        self._trigger.start(callback=on_trigger)
        self._active = True

    def wait_for_trigger(self, timeout: Optional[float] = None) -> bool:
        """
        Block until the next wake word trigger.
        Returns True if triggered, False if timeout expired.
        """
        return self._trigger.wait(timeout=timeout)

    def set_on_trigger(self, callback: Optional[Callable]) -> None:
        """Attach or clear a runtime wake-detection callback (used for mid-speech 'Bujji' pause)."""
        if self._trigger is not None and hasattr(self._trigger, "set_callback"):
            self._trigger.set_callback(callback)

    def pause(self):
        """Pause wake listening and release microphone stream."""
        if self._trigger and hasattr(self._trigger, "pause"):
            self._trigger.pause()

    def resume(self, echo_guard_delay: float = 0.6):
        """Resume wake listening and reopen microphone stream."""
        if self._trigger and hasattr(self._trigger, "resume"):
            self._trigger.resume(echo_guard_delay=echo_guard_delay)

    def reopen_stream(self, refresh_devices: bool = False) -> bool:
        """Reopen the underlying wake microphone stream cleanly after sleep/wake or stall."""
        if self._trigger and hasattr(self._trigger, "reopen_stream"):
            return bool(self._trigger.reopen_stream(refresh_devices=refresh_devices))
        return False

    def stop(self):
        """Shut down the background listener."""
        if self._trigger:
            self._trigger.stop()
        self._active = False

    @property
    def mode(self) -> TriggerMode:
        return self._mode

    @property
    def mode_description(self) -> str:
        if self._mode == TriggerMode.VOSK:
            return "Vosk Wake Word (always listening for 'Bujji')"
        if self._mode == TriggerMode.HOTKEY:
            return f"Hotkey [{self._hotkey.upper()}]"
        if self._mode == TriggerMode.OPENWAKEWORD:
            return "OpenWakeWord (say 'Bujji')"
        return "Enter key"
