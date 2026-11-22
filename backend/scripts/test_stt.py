"""
scripts/test_stt.py -- Verification script for quiet and fast speech recognition.

Evaluates speech recognition performance across multiple synthetic volume levels:
  - 100% (Normal volume)
  - 50%  (-6 dBFS)
  - 25%  (-12 dBFS)
  - 10%  (-20 dBFS, quiet/whispered speech)

Compares:
  - OLD settings (No 80Hz filter, old VAD cutoff 0.45, no initial prompt, no gain boost)
  - NEW settings (80Hz high-pass, safe RMS gain / peak 0.90, VAD threshold 0.30, vocabulary priming, rapidfuzz resolution)

Outputs a structured comparison table with:
  - Volume scale & raw RMS
  - Old transcript & latency
  - New transcript & latency
  - Preprocessed RMS & added latency
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import Dict, List, Tuple

# Ensure backend is on sys.path
_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

import env_setup  # noqa: F401
import numpy as np
import soundfile as sf
from faster_whisper import WhisperModel

from stt.config import STTConfig
from stt.preprocess import preprocess_audio, calculate_rms_and_peak
from stt.transcriber import WhisperTranscriber
from stt.vad import EnergyVAD


def load_test_audio(wav_path: Optional[str] = None, max_duration_s: float = 6.0) -> Tuple[np.ndarray, int]:
    """Load or locate an audio file suitable for testing."""
    candidates = []
    if wav_path:
        candidates.append(Path(wav_path))

    # Known audio files in Bujji repository
    candidates.extend([
        _BACKEND_DIR / "bujji_output.wav",
        _BACKEND_DIR.parent / "Bujji" / "voice_samples" / "reference.wav",
        _BACKEND_DIR.parent / "data" / "test_telugu_tts.wav",
    ])

    for c in candidates:
        if c.exists():
            data, sr = sf.read(str(c), dtype="float32", always_2d=False)
            if data.ndim > 1:
                data = data.mean(axis=1)
            # Clip to max_duration_s for rapid benchmark
            sample_len = min(len(data), int(sr * max_duration_s))
            print(f"Loaded test audio: {c.name} ({sample_len / sr:.1f}s at {sr} Hz)")
            return data[:sample_len], sr

    # Fallback: synthesize a simple synthetic test phrase if no audio found
    print("Warning: No WAV file found on disk. Generating 440 Hz test tone.")
    sr = 16000
    t = np.linspace(0, 3.0, sr * 3, endpoint=False, dtype=np.float32)
    tone = (0.2 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    return tone, sr


def transcribe_old_settings(
    model: WhisperModel,
    audio: np.ndarray,
    sr: int,
    vad: EnergyVAD,
) -> Tuple[str, float, float]:
    """
    Transcribe audio with the OLD settings:
      - EnergyVAD pre-screen at -40 dBFS (causes quiet speech to drop)
      - No 80 Hz high-pass filter
      - No safe RMS gain boost
      - faster-whisper VAD threshold = 0.45 (cuts off quiet speech)
      - No initial prompt, no hotwords, no rapidfuzz resolver
    """
    t0 = time.time()
    # Old VAD pre-screening (at -40 dBFS)
    vad_res = vad.analyse(audio, sr)
    if not vad_res.has_speech:
        latency = (time.time() - t0) * 1000
        return "[REJECTED: vad_no_speech]", vad_res.rms_db, latency

    # Transcribe without high-pass filter and with default VAD threshold
    try:
        segments_gen, _ = model.transcribe(
            audio,
            language="en",
            beam_size=5,
            temperature=0.0,
            condition_on_previous_text=False,
            vad_filter=True,
            vad_parameters={
                "threshold": 0.45,  # Old cutoff
                "min_silence_duration_ms": 300,
                "speech_pad_ms": 200,
            },
        )
        segments = list(segments_gen)
        text = " ".join([s.text.strip() for s in segments]).strip()
        if not text:
            text = "[NO_SPEECH]"
    except Exception as e:
        text = f"[ERROR: {e}]"

    latency = (time.time() - t0) * 1000
    _, rms_db, _ = calculate_rms_and_peak(audio)
    return text, rms_db, latency


def transcribe_new_settings(
    transcriber: WhisperTranscriber,
    audio: np.ndarray,
    sr: int,
) -> Tuple[str, float, float, float]:
    """
    Transcribe audio with the NEW settings:
      - Preprocessing (80Hz high-pass + RMS boost to target_peak 0.90)
      - faster-whisper VAD threshold = 0.30
      - Multi-temperature fallback (0.0, 0.2, 0.4)
      - Vocabulary priming & rapidfuzz resolution
    """
    t0 = time.time()
    result = transcriber.transcribe_numpy(audio, sample_rate=sr)
    latency = (time.time() - t0) * 1000

    text = result.text if result.accepted else f"[REJECTED: {result.rejection_reason}]"
    boosted_rms_db = result.stats.get("rms_after_db", -100.0)
    raw_rms_db = result.stats.get("rms_before_db", -100.0)

    return text, raw_rms_db, boosted_rms_db, latency


def run_benchmark(wav_path: Optional[str] = None):
    print("=" * 78)
    print("  BUJJI AI — Speech Recognition Accuracy & Volume Scaling Benchmark")
    print("=" * 78)

    raw_audio, sr = load_test_audio(wav_path)
    old_vad = EnergyVAD(sample_rate=sr, energy_threshold_db=-40.0)

    # Initialize models
    print("\nLoading models for benchmark...")
    t_m = time.time()
    whisper_raw_model = WhisperModel(
        "small", device="cpu", compute_type="int8", download_root=str(env_setup.WHISPER_CACHE)
    )

    new_cfg = STTConfig.from_env()
    new_cfg.debug_audio = True  # Enable debug mode to write WAVs and log RMS
    new_cfg.debug_audio_dir = Path("debug_audio")
    new_transcriber = WhisperTranscriber(config=new_cfg)
    print(f"Models loaded in {time.time() - t_m:.2f}s.\n")

    scales = [
        (1.00, "100% (Normal)"),
        (0.50, " 50% (-6 dB) "),
        (0.25, " 25% (-12 dB)"),
        (0.10, " 10% (-20 dB)"),
    ]

    results: List[Dict] = []

    print("-" * 78)
    print("Running evaluations across volume levels (100% -> 10%)...")
    print("-" * 78)

    for scale, label in scales:
        scaled_audio = (raw_audio * scale).astype(np.float32)

        # 1. Run OLD
        old_text, old_rms, old_lat = transcribe_old_settings(
            whisper_raw_model, scaled_audio, sr, old_vad
        )

        # 2. Run NEW
        new_text, _, new_boosted_rms, new_lat = transcribe_new_settings(
            new_transcriber, scaled_audio, sr
        )

        added_lat = new_lat - old_lat

        results.append({
            "label": label,
            "scale": scale,
            "raw_rms": old_rms,
            "boosted_rms": new_boosted_rms,
            "old_text": old_text,
            "old_lat": old_lat,
            "new_text": new_text,
            "new_lat": new_lat,
            "added_lat": added_lat,
        })

    # Print Table
    print("\n" + "=" * 90)
    print(f"{'Volume':<15} | {'Raw RMS':<9} | {'Old Settings Transcript':<25} | {'New Settings Transcript':<25} | {'Old ms':<6} | {'New ms':<6} | {'Diff ms':<8}")
    print("-" * 90)
    for r in results:
        v = r["label"]
        raw = f"{r['raw_rms']:.1f} dB"
        old_t = r["old_text"][:24]
        new_t = r["new_text"][:24]
        o_ms = f"{r['old_lat']:.0f}"
        n_ms = f"{r['new_lat']:.0f}"
        d_ms = f"{r['added_lat']:+.0f} ms"
        print(f"{v:<15} | {raw:<9} | {old_t:<25} | {new_t:<25} | {o_ms:<6} | {n_ms:<6} | {d_ms:<8}")
    print("=" * 90)

    print("\n  Summary of Preprocessing Gains:")
    for r in results:
        gain = r["boosted_rms"] - r["raw_rms"]
        print(f"  * {r['label']}: Raw {r['raw_rms']:.1f} dBFS -> Boosted {r['boosted_rms']:.1f} dBFS (Gain: {gain:+.1f} dB)")

    print(f"\n  Debug audio files written to: {Path('debug_audio').resolve()}")
    print("  Benchmark complete.\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Bujji STT Accuracy Benchmark")
    parser.add_argument("--wav", type=str, default=None, help="Path to test WAV audio")
    args = parser.parse_args()
    run_benchmark(args.wav)
