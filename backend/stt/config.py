"""
stt/config.py -- Centralized configuration for Speech-to-Text (STT) pipeline.

All tunable STT parameters (preprocessing, capture timing, decoding, VAD,
vocabulary, and fuzzy command resolution) reside here. No magic numbers in the
main loop.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

def _cuda_available() -> bool:
    """Return True if PyTorch is installed and CUDA is available, lazily importing torch."""
    try:
        import torch

        return bool(torch.cuda.is_available())
    except Exception:
        return False


def _detect_device_and_compute_type(requested_device: Optional[str] = None, requested_compute: Optional[str] = None) -> Tuple[str, str]:
    """Auto-detect optimal device and compute_type for faster-whisper."""
    if requested_device and requested_device != "auto":
        dev = requested_device.lower()
    else:
        dev = "cuda" if _cuda_available() else "cpu"

    if requested_compute and requested_compute != "auto":
        compute = requested_compute
    else:
        if dev == "cuda":
            compute = "int8_float16"
        else:
            compute = "int8"

    return dev, compute


@dataclass
class STTConfig:
    """Configuration for audio preprocessing, capture, transcription, and command resolution."""

    # ── 1. Audio Preprocessing ────────────────────────────────────────────────
    sample_rate: int = 16000
    highpass_cutoff_hz: float = 80.0
    highpass_order: int = 4
    target_peak: float = 0.90
    target_rms_db: float = -20.0
    max_gain_db: float = 30.0          # Max allowable gain boost (+30 dB ~ 31.6x)
    min_energy_threshold: float = 1e-6 # Protect against dividing by near-zero on silence
    denoise: bool = False              # Optional noisereduce (OFF by default)
    denoise_stationary: bool = True
    debug_audio: bool = False          # When True, writes before/after WAVs to debug_audio_dir
    debug_audio_dir: Path = field(default_factory=lambda: Path("debug_audio"))

    # ── 2. Capture Timing (Push-to-Talk & Silence detector) ───────────────────
    pre_roll_ms: int = 300             # Capture 300ms before keypress to prevent clipping fast speech
    post_roll_ms: int = 300            # Continue recording 300ms after key release for word endings

    # ── 3. Model & faster-whisper Decoding ───────────────────────────────────
    model_size: str = "base"           # CPU EN-first default ('base' per S1.2 measured 706ms vs small 2380ms); BUJJI_WHISPER_MODEL=small overrides
    device: str = "auto"               # 'auto', 'cpu', or 'cuda'
    compute_type: str = "auto"         # 'auto', 'int8', 'float16', 'int8_float16'
    stt_language: str = "en"           # 'en', 'te', or 'auto' (default: 'en' to avoid auto-detect misfires)
    beam_size: int = 1
    best_of: int = 1
    cpu_threads: int = 10
    temperature: Tuple[float, ...] = (0.0,)
    condition_on_previous_text: bool = False

    # VAD inside faster-whisper (Silero VAD — disabled by default on CPU since
    # SilenceBasedRecorder already trims silence via EnergyVAD)
    vad_filter: bool = False
    vad_threshold: float = 0.30        # 0.30 permits quiet speech (default 0.45-0.50 cuts off quiet speech)
    vad_min_silence_duration_ms: int = 500
    vad_speech_pad_ms: int = 400
    vad_min_speech_duration_ms: int = 200

    # Prompts & Vocabulary (bilingual / English-only priming so EN won't skew to Telugu)
    english_initial_prompt: str = (
        "Bujji, open Chrome, GitHub, Claude, Claude AI, ChatGPT, Gemini, Perplexity, "
        "WhatsApp, YouTube, Spotify, VS Code, Antigravity, Notepad. "
        "Search ChatGPT, search Claude, send WhatsApp message to Karthik, Amma, or Bujji."
    )
    initial_prompt: str = (
        "నమస్కారం బుజ్జి, మీరు ఎలా ఉన్నారు? బాగున్నారా? వాట్సాప్ మెసేజ్, యూట్యూబ్."
    )
    hotwords: str = (
        "Bujji Hey Bujji Claude Claude AI ChatGPT GitHub Gemini Perplexity Cursor Antigravity "
        "WhatsApp YouTube Spotify Chrome VS Code Notepad Calculator Karthik Jashwanth Amma Annaya Kattappa"
    )

    # ── 4. Fuzzy Command Resolution ──────────────────────────────────────────
    fuzzy_threshold: float = 85.0      # Score (0-100) above which entity is resolved
    fuzzy_ambiguity_margin: float = 5.0 # If top 2 matches are within this score, mark ambiguous

    known_apps: List[str] = field(default_factory=lambda: [
        "whatsapp", "chrome", "google chrome", "youtube", "spotify",
        "claude", "claude ai", "chatgpt", "gemini", "perplexity",
        "github", "github desktop", "cursor", "antigravity",
        "instagram", "telegram", "discord", "slack", "teams", "microsoft teams",
        "vs code", "vscode", "visual studio code", "notepad", "notepad++",
        "word", "excel", "powerpoint", "outlook", "phone link", "vlc",
        "calculator", "camera", "settings", "file explorer", "edge",
        "microsoft edge", "firefox", "brave", "opera", "terminal",
        "powershell", "clock", "task manager", "paint", "photos",
    ])

    known_contacts: List[str] = field(default_factory=lambda: [
        "Karthik", "Mom", "Dad", "Jashwanth", "Rahul", "Priya",
        "Suresh", "Ramesh", "Ananya", "Anaya", "Annaya", "Anna", "Ravi", "Vijay",
    ])

    def get_resolved_device_and_compute(self) -> Tuple[str, str]:
        """Resolve 'auto' device and compute_type to actual values."""
        # If GPU available and user wants large-v3-turbo / distil-large-v3
        dev, compute = _detect_device_and_compute_type(self.device, self.compute_type)
        return dev, compute

    @classmethod
    def from_env(cls) -> "STTConfig":
        """Load STT configuration from environment variables with sensible defaults."""
        debug_audio = os.environ.get("BUJJI_STT_DEBUG_AUDIO", "0").lower() in ("1", "true", "yes")
        debug_dir = Path(os.environ.get("BUJJI_STT_DEBUG_DIR", "debug_audio"))
        denoise = os.environ.get("BUJJI_STT_DENOISE", "0").lower() in ("1", "true", "yes")

        # Language: BUJJI_LANGUAGE ("en", "te", "auto")
        lang = os.environ.get("BUJJI_LANGUAGE", "en").strip().lower()
        if lang not in ("en", "te", "auto"):
            lang = "en"

        # Model: EN-first CPU default 'base' (S1.2 measured 706ms p50 vs small 2380ms);
        # 'small' for te/auto or when explicitly set via BUJJI_WHISPER_MODEL.
        raw_model_env = os.environ.get("BUJJI_WHISPER_MODEL")
        if raw_model_env is not None:
            model_size = raw_model_env.strip()
            if not model_size:
                from voice.contracts import StreamingSTTError

                raise StreamingSTTError(
                    "BUJJI_WHISPER_MODEL is empty; specify a valid model (e.g. base, small, medium).",
                    details={"env": "BUJJI_WHISPER_MODEL"},
                )
        else:
            model_size = "base" if lang == "en" else "small"

        # If CUDA is available and user hasn't pinned model, prefer large-v3-turbo
        if _cuda_available() and raw_model_env is None:
            model_size = "large-v3-turbo"

        pre_roll = int(os.environ.get("BUJJI_STT_PRE_ROLL_MS", "300"))
        post_roll = int(os.environ.get("BUJJI_STT_POST_ROLL_MS", "300"))
        vad_thresh = float(os.environ.get("BUJJI_STT_VAD_THRESHOLD", "0.30"))
        fuzzy_thresh = float(os.environ.get("BUJJI_STT_FUZZY_THRESHOLD", "85.0"))

        try:
            from stt.vocab import build_vocab_prompts

            vocab = build_vocab_prompts()
            en_prompt = vocab.english_prompt
            bi_prompt = vocab.bilingual_prompt
            hotwords = vocab.hotwords
        except Exception:
            en_prompt = cls.english_initial_prompt
            bi_prompt = cls.initial_prompt
            hotwords = cls.hotwords

        return cls(
            model_size=model_size,
            stt_language=lang,
            denoise=denoise,
            debug_audio=debug_audio,
            debug_audio_dir=debug_dir,
            pre_roll_ms=pre_roll,
            post_roll_ms=post_roll,
            vad_threshold=vad_thresh,
            fuzzy_threshold=fuzzy_thresh,
            english_initial_prompt=en_prompt,
            initial_prompt=bi_prompt,
            hotwords=hotwords,
        )


# Singleton instance
_DEFAULT_CONFIG: Optional[STTConfig] = None


def get_stt_config() -> STTConfig:
    """Return the global STTConfig instance, lazily instantiated from env."""
    global _DEFAULT_CONFIG
    if _DEFAULT_CONFIG is None:
        _DEFAULT_CONFIG = STTConfig.from_env()
    return _DEFAULT_CONFIG
