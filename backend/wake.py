"""
wake.py -- Swappable Wake Word Engine architecture for Bujji AI.

Provides:
  - WakeEngine (abstract base class protocol)
  - VoskWakeEngine (100% offline, local Vosk Kaldi recognizer)
  - OpenWakeWordEngine (stub for custom Bujji ONNX model)

Guarantees:
  - Sounddevice stream is completely closed on pause()
  - Zero mic contention with SilenceBasedRecorder
  - 2.0s trigger cooldown
  - Idle CPU target < 5%
"""

from __future__ import annotations

import collections
import json
import logging
import os
import queue
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Callable, List, Optional, Union

import numpy as np
import sounddevice as sd

logger = logging.getLogger(__name__)

# Named Timing & Echo Guard Constants
NO_SPEECH_TIMEOUT: float = 8.0          # Seconds to wait for user to start speaking before returning to IDLE
ECHO_GUARD_RESUME_DELAY_S: float = 0.6  # 600ms post-playback echo delay before resuming wake listener
GREETING_TO_RECORDER_DELAY_S: float = 0.25  # 250ms delay between greeting end and recorder mic open
DEFAULT_WAKE_COOLDOWN_S: float = 2.0    # 2.0s minimum gap between wake detections
DEFAULT_WAKE_GATE_AMP: int = 300        # Configurable silence threshold amplitude
DEFAULT_WAKE_MIN_CONF: float = 0.85     # Minimum confidence to accept detection

# Model Download Reference
VOSK_MODEL_URL = "https://alphacephei.com/vosk/models/vosk-model-small-en-in-0.4.zip"


def _auto_download_vosk_model(target_path: Path) -> bool:
    """Automatically downloads and extracts the lightweight Vosk model on a new machine."""
    import urllib.request
    import zipfile
    import shutil

    parent = target_path.parent
    parent.mkdir(parents=True, exist_ok=True)
    zip_dest = parent / "vosk_temp.zip"
    logger.info("[VoskWakeEngine] Offline wake model not found. Downloading lightweight model (54MB)...")
    print(f"\n[Bujji] Downloading offline wake word model (54MB) to {target_path}...")
    try:
        urllib.request.urlretrieve(VOSK_MODEL_URL, str(zip_dest))
        with zipfile.ZipFile(str(zip_dest), "r") as z:
            z.extractall(str(parent))

        extracted_name = "vosk-model-small-en-in-0.4"
        extracted_folder = parent / extracted_name
        if extracted_folder.exists() and extracted_folder != target_path:
            if target_path.exists():
                shutil.rmtree(str(target_path))
            extracted_folder.rename(target_path)

        if zip_dest.exists():
            zip_dest.unlink()
        logger.info("[VoskWakeEngine] Offline wake model downloaded and ready.")
        print("[Bujji] Wake word model installed successfully.\n")
        return True
    except Exception as exc:
        logger.error("[VoskWakeEngine] Auto-download failed: %s", exc)
        if zip_dest.exists():
            try:
                zip_dest.unlink()
            except Exception:
                pass
        return False


class WakeEngine(ABC):
    """Abstract protocol for swappable wake-word detection engines."""

    @abstractmethod
    def start(self, callback: Optional[Callable[[str, float, int], None]] = None) -> None:
        """Starts the audio capture and wake detection thread."""
        pass

    @abstractmethod
    def pause(self) -> None:
        """Fully closes the mic audio stream and pauses recognition."""
        pass

    @abstractmethod
    def resume(self, echo_guard_delay: float = 0.0) -> None:
        """Resets recognizer state, clears audio queues, and reopens the mic stream."""
        pass

    @abstractmethod
    def stop(self) -> None:
        """Stops the engine and terminates background threads."""
        pass

    @abstractmethod
    def wait(self, timeout: Optional[float] = None) -> bool:
        """Blocks until a wake event is detected or timeout expires."""
        pass

    @property
    @abstractmethod
    def is_running(self) -> bool:
        pass

    @property
    @abstractmethod
    def is_paused(self) -> bool:
        pass


class VoskWakeEngine(WakeEngine):
    """
    100% offline, low-CPU wake word engine powered by Vosk (Kaldi).
    Uses vosk-model-small-en-in with a restricted phonetic vocabulary grammar.
    """

    DEFAULT_VARIANTS = ["bujji", "buji", "boogie", "bugi", "booji", "bogie", "pudgy"]

    def __init__(
        self,
        model_path: Optional[Union[str, Path]] = None,
        sample_rate: int = 16000,
        variants: Optional[List[str]] = None,
        cooldown_s: float = DEFAULT_WAKE_COOLDOWN_S,
        device: Optional[Union[int, str]] = None,
        gate_amp: Optional[int] = None,
        min_conf: Optional[float] = None,
    ):
        self.sample_rate = sample_rate
        self.cooldown_s = cooldown_s
        self.device = device
        self.gate_amp = (
            gate_amp
            if gate_amp is not None
            else int(
                os.environ.get("WAKE_GATE_AMP")
                or os.environ.get("BUJJI_WAKE_GATE_AMP")
                or DEFAULT_WAKE_GATE_AMP
            )
        )
        self.min_conf = (
            min_conf
            if min_conf is not None
            else float(
                os.environ.get("WAKE_MIN_CONF")
                or os.environ.get("BUJJI_WAKE_MIN_CONF")
                or DEFAULT_WAKE_MIN_CONF
            )
        )

        backend_dir = Path(__file__).resolve().parent
        if model_path is None:
            self.model_path = backend_dir / "models" / "vosk-model-small-en-in"
        else:
            self.model_path = Path(model_path)

        # Configurable wake variants
        raw_variants = variants or list(self.DEFAULT_VARIANTS)
        self.configured_variants = [v.strip().lower() for v in raw_variants if v.strip()]

        # State management
        self._callback: Optional[Callable[[str, float], None]] = None
        self._event = threading.Event()
        self._running = False
        self._paused = False
        self._thread: Optional[threading.Thread] = None
        self._stream: Optional[sd.InputStream] = None
        self._audio_queue: queue.Queue = queue.Queue(maxsize=100)
        self._last_trigger_time: float = 0.0
        self._last_audio_time: float = time.monotonic()
        self._lock = threading.RLock()

        # Load Vosk Model & Recognizer
        self._load_model()

    def _load_model(self) -> None:
        """Initializes Vosk Model and KaldiRecognizer with restricted grammar."""
        if not self.model_path.exists():
            downloaded = _auto_download_vosk_model(self.model_path)
            if not downloaded or not self.model_path.exists():
                raise FileNotFoundError(
                    f"\n[Vosk Error] Model not found at: {self.model_path}\n"
                    f"Please download 'vosk-model-small-en-in' from:\n"
                    f"  {VOSK_MODEL_URL}\n"
                    f"and extract it into:\n"
                    f"  {self.model_path}\n"
                )

        try:
            from vosk import Model, KaldiRecognizer  # noqa: PLC0415
        except ImportError:
            raise ImportError(
                "Vosk library not installed in current environment. "
                "Run: pip install vosk"
            )

        logger.info("[VoskWakeEngine] Loading Vosk model from: %s", self.model_path)
        self._model = Model(str(self.model_path))

        # Check which variants exist in the acoustic dictionary
        self.active_variants: List[str] = []
        ignored_variants: List[str] = []
        for v in self.configured_variants:
            idx = self._model.vosk_model_find_word(v)
            if idx != -1:
                self.active_variants.append(v)
            else:
                ignored_variants.append(v)

        if ignored_variants:
            logger.info(
                "[VoskWakeEngine] Note: Vocabulary words missing from acoustic dictionary: %s",
                ignored_variants,
            )

        # Fallback safeguard: if none matched dictionary, ensure at least boogie/bogie are included
        if not self.active_variants:
            for fallback in ["boogie", "bogie"]:
                if self._model.vosk_model_find_word(fallback) != -1:
                    self.active_variants.append(fallback)

        logger.info("[VoskWakeEngine] Active phonetic vocabulary: %s", self.active_variants)
        if "boogie" in self.active_variants:
            logger.info(
                "[VoskWakeEngine] Note: 'boogie' is the primary acoustic match for 'Bujji' in this vocabulary; "
                "monitor for potential false triggers during English speech containing 'book'/'boogie'."
            )

        # Build grammar list: words + "[unk]" for background rejection
        grammar_list = list(self.active_variants) + ["[unk]"]
        grammar_json = json.dumps(grammar_list)

        self._recognizer = KaldiRecognizer(self._model, self.sample_rate, grammar_json)
        self._recognizer.SetWords(True)
        self._recognizer.SetPartialWords(True)

    def _audio_callback(self, indata, frames, time_info, status):
        """sounddevice C callback pushes 16-bit PCM chunks to audio queue."""
        if status:
            logger.debug("[VoskWakeEngine] InputStream status: %s", status)
        if self._running and not self._paused:
            self._last_audio_time = time.monotonic()
            try:
                self._audio_queue.put_nowait(indata.copy())
            except queue.Full:
                pass

    @staticmethod
    def _refresh_portaudio_devices() -> None:
        """Re-initialize PortAudio so Windows Sleep/Wake & hotplugged mics become visible."""
        try:
            sd._terminate()
            sd._initialize()
            logger.info("[VoskWakeEngine] Refreshed PortAudio device list.")
        except Exception as exc:
            logger.debug("[VoskWakeEngine] PortAudio refresh notice: %s", exc)

    def _open_stream(self, retries: int = 5, retry_delay_s: float = 1.5) -> None:
        """
        Opens sounddevice input stream with bounded retry so Windows boot-time audio
        driver initialization delays don't crash the background listener.
        """
        with self._lock:
            if self._stream is not None:
                return

            last_exc: Optional[Exception] = None
            attempts = max(1, int(retries))
            for attempt in range(1, attempts + 1):
                stream = None
                try:
                    stream = sd.InputStream(
                        samplerate=self.sample_rate,
                        channels=1,
                        dtype="int16",
                        blocksize=1600,  # 100ms chunks for fast wake + clean pause/resume
                        device=self.device,
                        callback=self._audio_callback,
                    )
                    stream.start()
                    self._stream = stream
                    self._last_audio_time = time.monotonic()
                    logger.debug("[VoskWakeEngine] sounddevice InputStream opened and started.")
                    return
                except Exception as exc:
                    last_exc = exc
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass
                    if attempt < attempts:
                        delay = retry_delay_s * attempt
                        logger.warning(
                            "[VoskWakeEngine] Audio InputStream open failed (attempt %d/%d: %s); retrying in %.1fs...",
                            attempt, attempts, exc, delay,
                        )
                        if attempt >= 1:
                            self._refresh_portaudio_devices()
                        time.sleep(delay)

            raise last_exc  # type: ignore[misc]

    def reopen_stream(self, refresh_devices: bool = False) -> bool:
        """Safely close and reopen the wake microphone stream (e.g., after sleep/wake or stall)."""
        with self._lock:
            if not self._running or self._paused:
                return False
            self._close_stream()
            if refresh_devices:
                self._refresh_portaudio_devices()
            while not self._audio_queue.empty():
                try:
                    self._audio_queue.get_nowait()
                except queue.Empty:
                    break
            try:
                self._recognizer.Reset()
            except Exception:
                pass
            try:
                self._open_stream(retries=8, retry_delay_s=1.5)
                logger.info("[VoskWakeEngine] Microphone stream reopened cleanly.")
                return True
            except Exception as exc:
                self._last_audio_time = time.monotonic()
                logger.error("[VoskWakeEngine] Failed to reopen microphone stream: %s", exc)
                return False

    def _close_stream(self) -> None:
        """Fully stops and closes sounddevice input stream."""
        with self._lock:
            if self._stream is not None:
                try:
                    self._stream.stop()
                    self._stream.close()
                except Exception as e:
                    logger.debug("[VoskWakeEngine] Stream close notice: %s", e)
                finally:
                    self._stream = None
                logger.debug("[VoskWakeEngine] sounddevice InputStream fully closed.")

    def _extract_match(
        self, payload: dict, text_key: str, words_key: str, default_conf: float
    ) -> tuple[bool, str, float]:
        """Extracts a wake variant and its measured Vosk confidence from a result payload."""
        text = (payload.get(text_key) or "").strip().lower()
        for word in text.split():
            if word in self.active_variants:
                conf = default_conf
                for item in payload.get(words_key) or ():
                    if item.get("word", "").lower() == word and "conf" in item:
                        conf = float(item["conf"])
                        break
                return True, word, conf
        return False, "", 0.0

    def set_callback(self, callback: Optional[Callable]) -> None:
        """Update or clear the wake-word trigger callback safely at runtime."""
        self._callback = callback

    def _emit_wake(self, matched_word: str, conf: float, detected_peak: int, pre_roll) -> None:
        """Handles cooldown, state reset, and callback dispatch on accepted wake match."""
        now = time.time()
        if (now - self._last_trigger_time) < self.cooldown_s:
            logger.debug(
                "[VoskWakeEngine] Ignoring '%s' trigger during cooldown (%.2fs)",
                matched_word,
                now - self._last_trigger_time,
            )
            self._recognizer.Reset()
            return

        self._last_trigger_time = now
        logger.info(
            "[VoskWakeEngine] Wake detection: '%s' (conf=%.2f, peak_amp=%d)",
            matched_word,
            conf,
            detected_peak,
        )

        self._recognizer.Reset()
        pre_roll.clear()
        while not self._audio_queue.empty():
            try:
                self._audio_queue.get_nowait()
            except queue.Empty:
                break

        self._event.set()
        if self._callback:
            try:
                import inspect
                sig = inspect.signature(self._callback)
                if len(sig.parameters) >= 3:
                    self._callback(matched_word, conf, detected_peak)
                else:
                    self._callback(matched_word, conf)
            except Exception as cb_err:
                logger.error("[VoskWakeEngine] Callback error: %s", cb_err)

    def _listen_loop(self) -> None:
        """Worker thread processing audio chunks through Vosk recognizer with energy gate, pre-roll, and hangover."""
        logger.info(
            "[VoskWakeEngine] Listening loop started (gate_amp=%d, min_conf=%.2f).",
            self.gate_amp,
            self.min_conf,
        )
        pre_roll: collections.deque = collections.deque(maxlen=5)  # ~500ms circular pre-roll buffer
        hangover = 0
        gate_open = False
        current_peak = 0

        self._last_audio_time = time.monotonic()
        while self._running:
            if self._paused:
                time.sleep(0.05)
                self._last_audio_time = time.monotonic()
                continue

            try:
                chunk = self._audio_queue.get(timeout=0.1)
                self._last_audio_time = time.monotonic()
            except queue.Empty:
                if self._stream is not None and self._running and not self._paused:
                    silent_for = time.monotonic() - self._last_audio_time
                    stream_inactive = not bool(getattr(self._stream, "active", True))
                    if silent_for > 3.5 or stream_inactive:
                        logger.warning(
                            "[VoskWakeEngine] Audio stream stalled (inactive=%s, no frames for %.1fs); recovering...",
                            stream_inactive,
                            silent_for,
                        )
                        self.reopen_stream(refresh_devices=True)
                continue

            if not self._running or self._paused:
                continue

            max_amp = int(np.max(np.abs(chunk))) if hasattr(chunk, "__len__") and len(chunk) > 0 else 0
            is_above_threshold = max_amp >= self.gate_amp
            matched = False
            matched_word = ""
            conf = 0.0

            if is_above_threshold:
                hangover = 4  # ~400ms hangover after voice drops below threshold
                if not gate_open:
                    gate_open = True
                    current_peak = max_amp
                    # Feed pre-roll buffer once so initial syllable of 'Bujji' is never clipped
                    while pre_roll:
                        pr_chunk = pre_roll.popleft()
                        pr_bytes = pr_chunk.tobytes() if hasattr(pr_chunk, "tobytes") else bytes(pr_chunk)
                        self._recognizer.AcceptWaveform(pr_bytes)
                else:
                    current_peak = max(current_peak, max_amp)
            else:
                if hangover > 0:
                    hangover -= 1
                    current_peak = max(current_peak, max_amp)
                elif gate_open:
                    # Hangover just expired: flush trailing utterance cleanly, check match, and close gate
                    final_res = json.loads(self._recognizer.FinalResult())
                    matched, matched_word, conf = self._extract_match(final_res, "text", "result", 1.0)
                    detected_peak = current_peak
                    self._recognizer.Reset()
                    gate_open = False
                    current_peak = 0
                    pre_roll.append(chunk)
                    if matched and conf >= self.min_conf:
                        self._emit_wake(matched_word, conf, detected_peak, pre_roll)
                    elif matched:
                        logger.debug(
                            "[VoskWakeEngine] Ignored '%s': final conf %.2f < min_conf %.2f",
                            matched_word, conf, self.min_conf,
                        )
                    continue
                else:
                    # Gate closed during quiet background/silence: buffer pre-roll only, skip Kaldi decoding
                    pre_roll.append(chunk)
                    continue

            # Process active / hangover 16-bit PCM bytes with Kaldi recognizer
            data_bytes = chunk.tobytes() if hasattr(chunk, "tobytes") else bytes(chunk)
            if self._recognizer.AcceptWaveform(data_bytes):
                res = json.loads(self._recognizer.Result())
                matched, matched_word, conf = self._extract_match(res, "text", "result", 1.0)
            else:
                partial = json.loads(self._recognizer.PartialResult())
                matched, matched_word, conf = self._extract_match(partial, "partial", "partial_result", 0.0)

            if matched and conf < self.min_conf:
                logger.debug(
                    "[VoskWakeEngine] Ignored '%s': confidence %.2f below min_conf %.2f",
                    matched_word, conf, self.min_conf,
                )
                matched = False

            if matched:
                detected_peak = current_peak
                gate_open = False
                current_peak = 0
                hangover = 0
                self._emit_wake(matched_word, conf, detected_peak, pre_roll)

    def start(self, callback: Optional[Callable[[str, float], None]] = None) -> None:
        """Starts wake detection background worker."""
        with self._lock:
            if self._running:
                return
            self._callback = callback
            self._running = True
            self._paused = False
            self._event.clear()

            self._open_stream()
            self._thread = threading.Thread(
                target=self._listen_loop,
                daemon=True,
                name="vosk-wake-listener",
            )
            self._thread.start()
            logger.info("[VoskWakeEngine] Engine started successfully.")

    def pause(self) -> None:
        """
        Pauses wake listening and FULLY CLOSES the sounddevice InputStream.
        Guarantees zero mic contention with the conversational recorder.
        """
        with self._lock:
            if self._paused:
                return
            self._paused = True
            self._close_stream()
            self._recognizer.Reset()
            # Drain queue
            while not self._audio_queue.empty():
                try:
                    self._audio_queue.get_nowait()
                except queue.Empty:
                    break
            logger.info("[VoskWakeEngine] Paused: microphone stream closed and recognizer reset.")

    def resume(self, echo_guard_delay: float = ECHO_GUARD_RESUME_DELAY_S) -> None:
        """
        Resumes wake listening after playback.
        Applies echo guard delay, resets decoder, flushes queues, and reopens stream.
        """
        with self._lock:
            if not self._running or not self._paused:
                return

            if echo_guard_delay > 0:
                time.sleep(echo_guard_delay)

            # Flush queue and reset recognizer before opening mic
            while not self._audio_queue.empty():
                try:
                    self._audio_queue.get_nowait()
                except queue.Empty:
                    break
            self._recognizer.Reset()
            self._event.clear()

            self._open_stream()
            self._paused = False
            logger.info("[VoskWakeEngine] Resumed: microphone stream reopened (echo guard=%.2fs).", echo_guard_delay)

    def stop(self) -> None:
        """Stops the wake engine and shuts down thread and stream."""
        with self._lock:
            self._running = False
            self._paused = True
            self._close_stream()
            self._event.set()
            if self._thread and self._thread.is_alive():
                self._thread.join(timeout=1.5)
            self._thread = None
            logger.info("[VoskWakeEngine] Engine stopped.")

    def wait(self, timeout: Optional[float] = None) -> bool:
        """Blocks until wake detection event fires."""
        triggered = self._event.wait(timeout=timeout)
        if triggered:
            self._event.clear()
        return triggered

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_paused(self) -> bool:
        return self._paused


class OpenWakeWordEngine(WakeEngine):
    """
    OpenWakeWord engine stub for custom Bujji ONNX wake model.
    TODO: Integrate custom 'Bujji.onnx' when model training is finalized.
    """

    def __init__(self, model_path: Optional[Union[str, Path]] = None):
        self.model_path = model_path
        self._running = False
        self._paused = False
        self._event = threading.Event()
        logger.info("[OpenWakeWordEngine] Stub initialized (custom model not yet attached).")

    def start(self, callback: Optional[Callable[[str, float], None]] = None) -> None:
        # TODO: Implement openWakeWord loading and inference
        self._running = True

    def pause(self) -> None:
        self._paused = True

    def resume(self, echo_guard_delay: float = 0.0) -> None:
        self._paused = False

    def stop(self) -> None:
        self._running = False

    def wait(self, timeout: Optional[float] = None) -> bool:
        return self._event.wait(timeout=timeout)

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_paused(self) -> bool:
        return self._paused
