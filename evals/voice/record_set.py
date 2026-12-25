"""
evals/voice/record_set.py -- Resumable 100-command personal voice eval recorder.

Records 16 kHz mono WAV files locally under evals/voice/audio/ (gitignored).
Supports split sessions: stop anytime with 'q' and re-run later to resume where you left off.

Usage:
    python evals/voice/record_set.py
    python evals/voice/record_set.py --redo te_001
    python evals/voice/record_set.py --duration 4.0
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Dict, List

SCRIPT_DIR = Path(__file__).resolve().parent
MANIFEST_PATH = SCRIPT_DIR / "manifest.jsonl"
AUDIO_DIR = SCRIPT_DIR / "audio"
METADATA_PATH = AUDIO_DIR / "metadata.jsonl"
SAMPLE_RATE = 16000


def load_manifest(path: Path = MANIFEST_PATH) -> List[Dict]:
    items: List[Dict] = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                items.append(json.loads(line))
    return items


def record_clip(duration_s: float, sample_rate: int = SAMPLE_RATE):
    import sounddevice as sd

    print(f"  ● Recording for {duration_s:.1f}s — speak now...")
    audio = sd.rec(int(duration_s * sample_rate), samplerate=sample_rate, channels=1, dtype="float32")
    sd.wait()
    return audio.flatten()


def save_wav(path: Path, audio, sample_rate: int = SAMPLE_RATE) -> None:
    import soundfile as sf

    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), audio, sample_rate, subtype="PCM_16")


def count_recorded(items: List[Dict], audio_dir: Path) -> int:
    return sum(1 for it in items if (audio_dir / f"{it['id']}.wav").exists())


def main() -> int:
    parser = argparse.ArgumentParser(description="Record Bujji P1.6 personal voice eval set.")
    parser.add_argument("--manifest", type=Path, default=MANIFEST_PATH)
    parser.add_argument("--audio-dir", type=Path, default=AUDIO_DIR)
    parser.add_argument("--duration", type=float, default=3.5, help="Clip length in seconds.")
    parser.add_argument("--redo", default=None, help="Re-record a specific item ID (e.g. te_001).")
    parser.add_argument("--all", action="store_true", help="Re-record all items from scratch.")
    args = parser.parse_args()

    items = load_manifest(args.manifest)
    total = len(items)
    args.audio_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 64)
    print("  BUJJI AI — P1.6 Personal Voice Eval Recorder")
    print(f"  Manifest : {args.manifest} ({total} prompts)")
    print(f"  Output   : {args.audio_dir} (gitignored)")
    print("  Controls : [Enter]=Record  r=Redo last  s=Skip  q=Save & Quit")
    print("=" * 64)

    done = count_recorded(items, args.audio_dir)
    print(f"  Progress : {done}/{total} already recorded.\n")

    queue_items = [
        it for it in items
        if (args.redo and it["id"] == args.redo)
        or (not args.redo and (args.all or not (args.audio_dir / f"{it['id']}.wav").exists()))
    ]
    if not queue_items:
        print(f"  All {total}/{total} prompts are already recorded! Run benchmark_stt.py next.")
        return 0

    meta_file = args.audio_dir / "metadata.jsonl"
    idx = 0
    while idx < len(queue_items):
        item = queue_items[idx]
        done = count_recorded(items, args.audio_dir)
        print(f"[{done}/{total}] ({item['lang']} | {item['category']})  ID={item['id']}")
        print(f"  SAY: \"{item['prompt_text']}\"")
        try:
            cmd = input("  [Enter]=record | s=skip | r=redo previous | q=quit > ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\n  Paused safely. Re-run anytime to resume.")
            break

        if cmd == "q":
            print(f"\n  Saved! Progress: {count_recorded(items, args.audio_dir)}/{total}. Re-run to resume.")
            break
        if cmd == "s":
            idx += 1
            print()
            continue
        if cmd == "r" and idx > 0:
            idx -= 1
            print()
            continue

        try:
            audio = record_clip(args.duration, SAMPLE_RATE)
        except Exception as exc:
            print(f"  [ERROR] Recording failed: {exc}")
            return 1

        wav_path = args.audio_dir / f"{item['id']}.wav"
        save_wav(wav_path, audio, SAMPLE_RATE)
        with meta_file.open("a", encoding="utf-8") as mf:
            mf.write(
                json.dumps(
                    {
                        "id": item["id"],
                        "lang": item["lang"],
                        "wav": str(wav_path.name),
                        "duration_s": args.duration,
                        "recorded_at_epoch": round(time.time(), 2),
                    }
                )
                + "\n"
            )
        print(f"  ✓ Saved {wav_path.name}  ({count_recorded(items, args.audio_dir)}/{total})\n")
        idx += 1

    final_done = count_recorded(items, args.audio_dir)
    print(f"Session finished. Progress: {final_done}/{total}.")
    if final_done == total:
        print("Ready! Run: python evals\\voice\\benchmark_stt.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
