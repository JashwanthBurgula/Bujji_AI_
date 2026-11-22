import numpy as np
from loguru import logger
from faster_whisper import WhisperModel
import sounddevice as sd
import threading
import queue
import time
from typing import Callable, Optional, Dict

try:
    from config.settings import settings
except ImportError:
    class DummySettings:
        WHISPER_MODEL = "tiny"
        WHISPER_DEVICE = "cpu"
    settings = DummySettings()

class VoiceInput:
    def __init__(self):
        self.model_size = getattr(settings, "WHISPER_MODEL", "tiny")
        self.device = getattr(settings, "WHISPER_DEVICE", "cpu")
        self.compute_type = "int8" if self.device == "cpu" else "float16"
        self.is_listening = False
        self.listen_thread = None
        self.audio_queue = queue.Queue()
        self.sample_rate = 16000
        
        try:
            logger.info(f"Loading Whisper model: {self.model_size} on {self.device}")
            self.model = WhisperModel(self.model_size, device=self.device, compute_type=self.compute_type)
        except Exception as e:
            logger.error(f"Failed to load Whisper model: {e}")
            self.model = None

    def transcribe_file(self, audio_path: str) -> Dict:
        if not self.model:
            return {"text": "", "language": "en", "confidence": 0.0}
        
        try:
            segments, info = self.model.transcribe(audio_path, beam_size=5)
            text = " ".join([segment.text for segment in segments]).strip()
            return {
                "text": text,
                "language": info.language,
                "confidence": info.language_probability
            }
        except Exception as e:
            logger.error(f"Transcription error: {e}")
            return {"text": "", "language": "en", "confidence": 0.0}

    def transcribe_audio(self, audio_data: np.ndarray, sample_rate: int = 16000) -> Dict:
        if not self.model:
            return {"text": "", "language": "en", "confidence": 0.0}
            
        try:
            # faster-whisper can process numpy arrays directly if normalized
            segments, info = self.model.transcribe(audio_data, beam_size=5)
            text = " ".join([segment.text for segment in segments]).strip()
            return {
                "text": text,
                "language": info.language,
                "confidence": info.language_probability
            }
        except Exception as e:
            logger.error(f"Transcription error: {e}")
            return {"text": "", "language": "en", "confidence": 0.0}

    def listen_once(self, timeout: float = 10.0) -> Optional[Dict]:
        logger.info("Listening...")
        recorded_audio = []
        silence_threshold = 0.01
        silence_frames = 0
        max_silence_frames = int(self.sample_rate / 1024 * 2) # 2 seconds of silence
        
        def callback(indata, frames, time_info, status):
            if status:
                logger.warning(status)
            recorded_audio.append(indata.copy())
            
        try:
            with sd.InputStream(samplerate=self.sample_rate, channels=1, callback=callback):
                start_time = time.time()
                while time.time() - start_time < timeout:
                    if recorded_audio:
                        latest_data = recorded_audio[-1]
                        volume = np.linalg.norm(latest_data) / len(latest_data)
                        if volume < silence_threshold:
                            silence_frames += 1
                        else:
                            silence_frames = 0
                            
                        if silence_frames > max_silence_frames and len(recorded_audio) > max_silence_frames:
                            break
                    time.sleep(0.1)
                    
            if not recorded_audio:
                return None
                
            audio_data = np.concatenate(recorded_audio, axis=0).flatten()
            audio_data = audio_data.astype(np.float32)
            
            return self.transcribe_audio(audio_data)
        except Exception as e:
            logger.error(f"Error during recording: {e}")
            return None

    def start_continuous_listening(self, callback: Callable) -> None:
        if self.is_listening:
            return
            
        self.is_listening = True
        self.listen_thread = threading.Thread(target=self._listen_loop, args=(callback,))
        self.listen_thread.daemon = True
        self.listen_thread.start()

    def _listen_loop(self, callback: Callable):
        while self.is_listening:
            result = self.listen_once(timeout=5.0)
            if result and result["text"]:
                callback(result)
            time.sleep(0.1)

    def stop_listening(self) -> None:
        self.is_listening = False
        if self.listen_thread:
            self.listen_thread.join(timeout=1.0)

voice_input = VoiceInput()
