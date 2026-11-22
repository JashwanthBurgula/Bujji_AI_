import time
import threading
import numpy as np
import sounddevice as sd
from loguru import logger
from typing import Callable
from core.voice_input import voice_input

class WakeWordDetector:
    def __init__(self, wake_word: str = 'bujji'):
        self.wake_word = wake_word.lower()
        self._is_running = False
        self.thread = None
        self.last_detect_time = 0
        self.cooldown = 2.0
        self.sample_rate = 16000

    @property
    def is_running(self) -> bool:
        return self._is_running

    def start(self, callback: Callable) -> None:
        if self._is_running:
            return
        
        self._is_running = True
        self.thread = threading.Thread(target=self._listen_loop, args=(callback,))
        self.thread.daemon = True
        self.thread.start()
        logger.info(f"Wake word detector started for '{self.wake_word}'")

    def stop(self) -> None:
        self._is_running = False
        if self.thread:
            self.thread.join(timeout=1.0)
        logger.info("Wake word detector stopped")

    def _listen_loop(self, callback: Callable):
        while self._is_running:
            try:
                # Record a small chunk of audio
                duration = 2.0
                recording = sd.rec(int(duration * self.sample_rate), samplerate=self.sample_rate, channels=1, dtype='float32')
                sd.wait()
                
                audio_data = recording.flatten()
                
                # Check for silence before transcribing
                if np.linalg.norm(audio_data) / len(audio_data) < 0.01:
                    continue

                result = voice_input.transcribe_audio(audio_data)
                if result and result['text']:
                    text = result['text'].lower()
                    if self.wake_word in text:
                        current_time = time.time()
                        if current_time - self.last_detect_time > self.cooldown:
                            self.last_detect_time = current_time
                            logger.info(f"Wake word '{self.wake_word}' detected!")
                            callback()
            except Exception as e:
                logger.error(f"Error in wake word detection: {e}")
                time.sleep(0.5)

wake_word_detector = WakeWordDetector()
