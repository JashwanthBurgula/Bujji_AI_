"""
env_setup.py -- MUST be the FIRST import in every file that uses
faster_whisper, TTS.api (coqui-tts), or fish_speech.

Cache locations are derived from the active project (paths.py), not a
hard-coded D:\\Bujji_AI install.
"""

import os
import sys
from pathlib import Path
from dotenv import load_dotenv

_backend = Path(__file__).resolve().parent
_root = _backend.parent
load_dotenv(_root / ".env", override=False)
load_dotenv(_backend / ".env", override=False)

if str(_backend) not in sys.path:
    sys.path.insert(0, str(_backend))

# Attach thread to interactive user desktop on Windows before COM / UIA / PyAutoGUI initialization
if sys.platform == "win32":
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hdesk = user32.OpenInputDesktop(0, False, 0x01FF)
        if hdesk:
            user32.SetThreadDesktop(hdesk)
    except Exception:
        pass

from paths import (  # noqa: E402
    CACHE_DIR,
    DATA_DIR,
    MODELS_DIR,
    ensure_dirs,
    log_resolved_paths,
    scrub_legacy_sys_path,
)

scrub_legacy_sys_path()
ensure_dirs()

HF_HOME_DIR = MODELS_DIR / "huggingface"
XTTS_CACHE = MODELS_DIR / "xtts"
WHISPER_CACHE = MODELS_DIR / "whisper"

for _d in [HF_HOME_DIR, XTTS_CACHE, WHISPER_CACHE, DATA_DIR / "voice_samples"]:
    _d.mkdir(parents=True, exist_ok=True)

os.environ.setdefault("HF_HOME", str(HF_HOME_DIR))
os.environ.setdefault("TRANSFORMERS_CACHE", str(HF_HOME_DIR / "transformers"))
os.environ.setdefault("TTS_HOME", str(XTTS_CACHE))
os.environ.setdefault("XDG_CACHE_HOME", str(CACHE_DIR))
os.environ.setdefault("TORCH_HOME", str(MODELS_DIR / "torch"))
os.environ.setdefault("BUJJI_DATA_DIR", str(DATA_DIR))

# Keep a stable alias used by older modules
BUJJI_DATA = DATA_DIR
VOICE_SAMPLES = DATA_DIR / "voice_samples"
LOGS_DIR = DATA_DIR / "logs"
TEMP_DIR = DATA_DIR / "temp"
DATASETS_DIR = DATA_DIR / "datasets"
OPENWAKEWORD_DIR = MODELS_DIR / "openwakeword"

try:
    log_resolved_paths()
except Exception:
    pass
