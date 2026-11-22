# Bujji — Phase 1: Push-to-Talk Voice Loop

## What this phase does
- Press Enter → speak → press Enter → Bujji replies in a cloned voice
- STT: faster-whisper medium (CPU, int8)
- LLM: Ollama + qwen2.5:7b
- TTS: XTTS-v2 via coqui-tts (pluggable — engine selection is config, not code)

## What it does NOT include yet
Wake word, silence detection, session memory, FastAPI backend, multi-user, Telugu.

## Prerequisites
1. Python 3.11
2. Ollama running: `ollama serve` + `ollama pull qwen2.5:7b`
3. PostgreSQL 17 running (for Phase 6 — not needed for Phase 1)
4. A WAV reference file for voice cloning (10-30 seconds of clear speech)

## Setup
```bash
# 1. Install torch FIRST (CPU build, avoids weights_only issue)
pip install torch==2.5.1+cpu torchaudio==2.5.1+cpu --index-url https://download.pytorch.org/whl/cpu

# 2. Install everything else
pip install -r requirements.txt

# 3. Copy and edit config
copy .env.example ../.env
# Edit ../.env: set BUJJI_VOICE_SAMPLE to your WAV file path
```

## Run Phase 1
```bash
cd D:\Bujji_AI\backend
python voice_loop.py --voice-sample "D:\Bujji\voice_samples\reference.wav"
```

## Success criteria
- `[Recording] Press ENTER to start...` appears
- You press Enter, speak, press Enter again
- `[You] <your words>` appears (Whisper transcript)
- `[Bujji] <reply>` appears (LLM output)
- Audio plays in the cloned voice
- Loop repeats. Ctrl-C exits cleanly.

## Phase 1 TTS compliance check
Run this to verify no engine SDK is imported outside tts/adapters/:
```bash
python -c "
import ast, pathlib, sys
violations = []
for f in pathlib.Path('.').rglob('*.py'):
    if 'tts/adapters' in str(f).replace('\\\\', '/') or str(f).endswith('env_setup.py'): continue
    src = f.read_text(errors='ignore')
    if 'from TTS' in src or 'import TTS' in src or 'coqui' in src:
        violations.append(str(f))
if violations:
    print('VIOLATION - TTS engine imported outside tts/adapters/:', violations); sys.exit(1)
else:
    print('OK - TTS abstraction is clean.')
"
```
