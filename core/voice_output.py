import os
import threading
import queue
import time
from loguru import logger
import sounddevice as sd
import soundfile as sf
import pyttsx3

try:
    from config.settings import settings
except ImportError:
    class DummySettings:
        TTS_MODEL = "tts_models/multilingual/multi-dataset/xtts_v2"
        VOICE_SAMPLE = None
    settings = DummySettings()

class VoiceOutput:
    def __init__(self):
        self.language = 'en'
        self.is_playing = False
        self.speech_queue = queue.Queue()
        self.worker_thread = threading.Thread(target=self._process_queue)
        self.worker_thread.daemon = True
        self.worker_thread.start()
        self.tts = None
        self.voice_sample_path = getattr(settings, "VOICE_SAMPLE_PATH", None)
        self.pyttsx3_engine = pyttsx3.init()
        
        try:
            from TTS.api import TTS
            logger.info("Loading Coqui TTS model...")
            model_name = getattr(settings, "TTS_MODEL", "tts_models/multilingual/multi-dataset/xtts_v2")
            self.tts = TTS(model_name=model_name).to("cpu")
            logger.info("Coqui TTS loaded successfully.")
        except Exception as e:
            logger.error(f"Failed to load Coqui TTS, falling back to pyttsx3: {e}")

    def speak(self, text: str, language: str = 'auto') -> None:
        if language == 'auto':
            # Basic heuristic for language
            language = 'te' if any('\u0C00' <= c <= '\u0C7F' for c in text) else 'en'
            
        self.is_playing = True
        try:
            if self.tts and self.voice_sample_path and os.path.exists(self.voice_sample_path):
                output_path = "temp_output.wav"
                self.tts.tts_to_file(
                    text=text,
                    file_path=output_path,
                    speaker_wav=self.voice_sample_path,
                    language=language
                )
                data, fs = sf.read(output_path)
                sd.play(data, fs)
                sd.wait()
                os.remove(output_path)
            else:
                self.pyttsx3_engine.say(text)
                self.pyttsx3_engine.runAndWait()
        except Exception as e:
            logger.error(f"Error during speech synthesis: {e}")
        finally:
            self.is_playing = False

    def speak_async(self, text: str, language: str = 'auto') -> None:
        self.speech_queue.put((text, language))

    def _process_queue(self):
        while True:
            text, lang = self.speech_queue.get()
            if text is None:
                break
            self.speak(text, lang)
            self.speech_queue.task_done()

    def save_audio(self, text: str, output_path: str, language: str = 'en') -> str:
        if self.tts and self.voice_sample_path and os.path.exists(self.voice_sample_path):
            self.tts.tts_to_file(
                text=text,
                file_path=output_path,
                speaker_wav=self.voice_sample_path,
                language=language
            )
            return output_path
        else:
            self.pyttsx3_engine.save_to_file(text, output_path)
            self.pyttsx3_engine.runAndWait()
            return output_path

    def load_voice_sample(self, sample_path: str) -> bool:
        if os.path.exists(sample_path):
            self.voice_sample_path = sample_path
            return True
        return False

    def set_language(self, language: str) -> None:
        self.language = language

    def stop_speaking(self) -> None:
        sd.stop()
        self.is_playing = False
        with self.speech_queue.mutex:
            self.speech_queue.queue.clear()

    def is_speaking(self) -> bool:
        return self.is_playing

voice_output = VoiceOutput()
