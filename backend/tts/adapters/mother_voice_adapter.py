from __future__ import annotations

import atexit
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import List, Optional, Callable, Any

from tts.engine import SpeakerProfile, TTSEngine


class GPUUnavailableError(RuntimeError):
    """Raised when GPU execution provider is required but unavailable."""


def verify_gpu_runtime(python_exe: Optional[Path] = None) -> dict:
    """Preflight check hardware execution providers for Mother Voice synthesis.

    Enforces the strict GPU-only gate. Returns a dict of device diagnostics.
    Raises GPUUnavailableError if no supported GPU execution provider is available.
    """
    import torch

    has_cuda = torch.cuda.is_available()
    has_xpu = hasattr(torch, "xpu") and torch.xpu.is_available()

    has_directml = False
    try:
        import torch_directml
        has_directml = torch_directml.is_available()
    except Exception:
        pass

    diagnostics = {
        "cuda": has_cuda,
        "xpu": has_xpu,
        "directml": has_directml,
        "torch_version": torch.__version__,
    }

    if not (has_cuda or has_xpu or has_directml):
        raise GPUUnavailableError(
            "Strict GPU-only gate blocked dynamic Mother Voice generation: "
            "Host hardware is Intel Core i7-1355U with Intel Iris Xe Graphics. "
            "No supported GPU execution provider (CUDA, Intel XPU/IPEX, or DirectML) "
            "is available in the PyTorch runtime (torch is CPU-only). "
            "Dynamic synthesis on CPU is prohibited per user latency policy "
            "to prevent 20-30s inference delays and thermal throttling."
        )

    return diagnostics


class MotherVoiceTTSEngine(TTSEngine):
    """Optional local Chatterbox mother-voice backend.

    The Chatterbox model runs in its own Python environment.
    Requests use a persistent JSON-lines worker and return WAV bytes.
    """

    LANGUAGE_CODES = {"en": "en", "te": "te"}

    def __init__(
        self,
        python_exe: Optional[str] = None,
        worker_script: Optional[str] = None,
        root_dir: Optional[str] = None,
        popen_factory: Optional[Callable[..., Any]] = None,
        enforce_gpu_gate: Optional[bool] = None,
    ):
        base = Path(
            root_dir
            or (Path(os.environ["LOCALAPPDATA"]) / "Bujji")
        )
        self._root = base
        self._python = Path(
            python_exe
            or base / "venv_chatterbox" / "Scripts" / "python.exe"
        )
        self._worker_script = Path(
            worker_script
            or base / "vc1_tools" / "vc1_mother_voice_worker.py"
        )
        self._popen_factory = popen_factory
        if enforce_gpu_gate is not None:
            self._enforce_gpu_gate = enforce_gpu_gate
        else:
            allow_cpu = os.environ.get("BUJJI_MOTHER_VOICE_ALLOW_CPU", "0").strip().lower() in {"1", "true", "yes"}
            gate_env = os.environ.get("BUJJI_MOTHER_VOICE_ENFORCE_GPU_GATE", "").strip().lower()
            if gate_env in {"0", "false", "no"}:
                self._enforce_gpu_gate = False
            elif allow_cpu:
                self._enforce_gpu_gate = False
            else:
                self._enforce_gpu_gate = True
        self._process = None
        self._lock = threading.RLock()
        atexit.register(self.close)

    @property
    def supported_languages(self) -> List[str]:
        return ["en", "te", "mixed"]

    def _resolve_generation_language(self, text: str, requested: str) -> str:
        """Resolve engine language for Chatterbox Multilingual TTS.

        Chatterbox-telugu requires language_id='te' with the Telugu reference
        for pure Telugu, Romanised Telugu, and Telugu-English code-switched text.
        Plain English text uses language_id='en' with the English reference.
        """
        req = (requested or "").lower().split("-")[0]
        if any("\u0C00" <= ch <= "\u0C7F" for ch in text):
            return "te"
        if req in ("te", "mixed", "te-en", "en-te", "telugu"):
            return "te"
        return "en"

    @staticmethod
    def _worker_stderr_target():
        """Avoid invalid OS stderr handle errors when parent runs via pythonw.exe."""
        if sys.platform == "win32":
            try:
                if sys.stderr is None:
                    return subprocess.DEVNULL
                os.fstat(2)
            except OSError:
                return subprocess.DEVNULL
        return None

    def _start_worker(self):
        if self._process is not None and self._process.poll() is None:
            return

        if not self._python.is_file():
            raise FileNotFoundError(
                f"Mother Voice Python environment not found: {self._python}"
            )
        if not self._worker_script.is_file():
            raise FileNotFoundError(
                f"Mother Voice worker not found: {self._worker_script}"
            )

        env = os.environ.copy()
        env["HF_HOME"] = str(self._root / "hf_cache")
        env["HF_HUB_OFFLINE"] = "1"
        env["TRANSFORMERS_OFFLINE"] = "1"
        env["HF_HUB_DISABLE_TELEMETRY"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"

        popen = self._popen_factory or subprocess.Popen
        popen_kwargs = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": self._worker_stderr_target(),
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
            "cwd": str(self._root),
            "env": env,
        }
        if sys.platform == "win32" and popen is subprocess.Popen:
            popen_kwargs["creationflags"] = (
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x00004000)
            )
        self._process = popen(
            [str(self._python), "-u", str(self._worker_script)],
            **popen_kwargs,
        )

        line = self._process.stdout.readline()
        if not line:
            code = self._process.poll()
            self.close()
            raise RuntimeError(
                f"Mother Voice worker exited during startup (code={code})."
            )

        try:
            ready = json.loads(line)
        except json.JSONDecodeError as exc:
            self.close()
            raise RuntimeError(
                f"Invalid worker startup response: {line[:200]!r}"
            ) from exc

        if not ready.get("ready"):
            error = ready.get("error", "Unknown worker startup error")
            self.close()
            raise RuntimeError(f"Mother Voice worker failed: {error}")

    def prewarm(self):
        """Pre-warm the worker process during assistant boot if GPU runtime is available."""
        if self._enforce_gpu_gate:
            try:
                verify_gpu_runtime(self._python)
            except GPUUnavailableError as exc:
                import logging
                logging.getLogger(__name__).warning("Mother Voice prewarm skipped: %s", exc)
                return

        with self._lock:
            try:
                self._start_worker()
            except Exception as exc:
                import logging
                logging.getLogger(__name__).warning("Mother Voice worker prewarm failed (%s); relying on phrase bank.", exc)

    def generate(
        self,
        text: str,
        language: str,
        speaker: SpeakerProfile,
    ) -> bytes:
        if not text or not text.strip():
            raise ValueError("MotherVoiceTTSEngine: text must not be empty.")

        mapped_lang = self._map_language(language)
        engine_lang = self._resolve_generation_language(text, mapped_lang)

        # Strict GPU-only gate
        if self._enforce_gpu_gate:
            verify_gpu_runtime(self._python)

        # Strict language correctness check for Chatterbox Telugu fine-tune
        if engine_lang == "en":
            raise RuntimeError(
                "Mother Voice dynamic synthesis error: Model 't3_mtl_te.safetensors' "
                "is a specialized fine-tune for Telugu and cannot synthesize pure English text without severe "
                "phonetic corruption. English mother voice requires an English-trained checkpoint "
                "or verified pre-rendered phrase."
            )

        # The feature is specifically configured to synthesize with the
        # consented mother profile; speaker is retained for interface parity.
        if speaker is None:
            raise ValueError("A SpeakerProfile is required.")

        with self._lock:
            try:
                self._start_worker()
            except Exception as exc:
                import logging
                logging.getLogger(__name__).warning("Mother Voice worker prewarm failed (%s); relying on phrase bank.", exc)
            process = self._process

            if process is None or process.poll() is not None:
                raise RuntimeError("Mother Voice worker is not running.")

            request = {
                "command": "generate",
                "language": engine_lang,
                "text": text,
                "steps": 4,
            }
            process.stdin.write(json.dumps(request, ensure_ascii=True) + "\n")
            process.stdin.flush()

            line = process.stdout.readline()
            if not line:
                self.close()
                raise RuntimeError("Mother Voice worker stopped unexpectedly.")

            try:
                response = json.loads(line)
            except json.JSONDecodeError as exc:
                raise RuntimeError(
                    f"Invalid worker response: {line[:200]!r}"
                ) from exc

            if not response.get("ok"):
                raise RuntimeError(
                    response.get("error", "Mother Voice generation failed.")
                )

            result = response.get("result") or {}
            output_path = Path(result.get("output_file", ""))
            if not output_path.is_file():
                raise FileNotFoundError(
                    f"Mother Voice output WAV not found: {output_path}"
                )

            try:
                wav_bytes = output_path.read_bytes()
            finally:
                # Main Bujji needs audio bytes, not a permanent WAV file for
                # every response. Standalone smoke-test outputs stay intact.
                try:
                    output_path.unlink()
                except OSError:
                    pass

            if not wav_bytes.startswith(b"RIFF") or b"WAVE" not in wav_bytes[:16]:
                raise RuntimeError("Mother Voice worker returned invalid WAV data.")

            return wav_bytes

    def close(self):
        with self._lock:
            process = self._process
            self._process = None

            if process is None:
                return

            try:
                if process.poll() is None:
                    try:
                        process.stdin.write(
                            json.dumps({"command": "shutdown"}) + "\n"
                        )
                        process.stdin.flush()
                    except (BrokenPipeError, OSError, ValueError):
                        pass

                    try:
                        process.stdin.close()
                    except (OSError, ValueError):
                        pass

                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
            except (OSError, ValueError):
                pass
