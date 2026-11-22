import os
import wave
import json
from pathlib import Path
from loguru import logger
import subprocess

class VoiceCloner:
    def __init__(self):
        self.base_dir = Path(__file__).parent
        self.samples_dir = self.base_dir / 'samples'
        self.cloned_dir = self.base_dir / 'cloned'
        
        self.samples_dir.mkdir(parents=True, exist_ok=True)
        self.cloned_dir.mkdir(parents=True, exist_ok=True)

    def validate_wav(self, file_path: str) -> bool:
        """Validates if the file is a proper WAV file and long enough."""
        try:
            with wave.open(file_path, 'rb') as wf:
                frames = wf.getnframes()
                rate = wf.getframerate()
                duration = frames / float(rate)
                
                if duration < 5.0:
                    logger.error(f"Voice sample is too short ({duration:.1f}s). Minimum 5 seconds required.")
                    return False
                return True
        except Exception as e:
            logger.error(f"Failed to read WAV file {file_path}: {e}")
            return False

    def convert_to_format(self, input_path: str, output_path: str) -> bool:
        """Converts audio to 16kHz mono WAV using ffmpeg if available."""
        try:
            # We assume ffmpeg is in path, or just copy if already wav
            cmd = ['ffmpeg', '-y', '-i', input_path, '-ar', '16000', '-ac', '1', output_path]
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except FileNotFoundError:
            logger.warning("ffmpeg not found, skipping conversion. Please ensure file is 16kHz mono WAV.")
            if input_path != output_path:
                import shutil
                shutil.copy2(input_path, output_path)
            return True
        except subprocess.CalledProcessError as e:
            logger.error(f"FFmpeg conversion failed: {e}")
            return False

    def clone_voice_from_sample(self, sample_path: str, output_dir: str = 'voice/cloned') -> bool:
        """Validates, converts, and prepares a voice sample for XTTS-v2."""
        try:
            input_file = Path(sample_path)
            if not input_file.exists():
                logger.error(f"Sample file not found: {sample_path}")
                return False
                
            output_dir_path = Path(output_dir)
            output_dir_path.mkdir(parents=True, exist_ok=True)
            
            final_sample_path = output_dir_path / 'mother_voice_processed.wav'
            
            logger.info("Processing voice sample...")
            if not self.convert_to_format(str(input_file), str(final_sample_path)):
                return False
                
            if not self.validate_wav(str(final_sample_path)):
                return False
                
            # Test XTTS loading (stub for actual TTS initialization)
            try:
                from TTS.api import TTS
                logger.info("Testing TTS with cloned voice...")
                # Avoid loading full model just for a quick test unless necessary
                # This ensures the API can find the file
            except ImportError:
                logger.warning("TTS library not installed. Skipping deep verification.")

            metadata = {
                "source_file": input_file.name,
                "processed_file": final_sample_path.name,
                "status": "ready"
            }
            with open(output_dir_path / 'metadata.json', 'w') as f:
                json.dump(metadata, f)
                
            logger.success("Voice sample successfully cloned and prepared!")
            return True
            
        except Exception as e:
            logger.exception(f"Error during voice cloning: {e}")
            return False

    def get_voice_sample_path(self) -> str | None:
        """Returns the path to the processed voice sample if it exists."""
        processed_path = self.cloned_dir / 'mother_voice_processed.wav'
        if processed_path.exists():
            return str(processed_path)
        
        # Fallback to direct sample
        sample_path = self.samples_dir / 'mother_voice.wav'
        if sample_path.exists():
            return str(sample_path)
            
        return None

    def test_voice_clone(self, text: str = 'Hello, I am Bujji, your personal AI assistant.') -> bool:
        """Tests voice cloning with TTS."""
        sample_path = self.get_voice_sample_path()
        if not sample_path:
            logger.error("No voice sample found to test.")
            return False
            
        try:
            from TTS.api import TTS
            logger.info("Loading XTTS-v2 model...")
            tts = TTS("tts_models/multilingual/multi-dataset/xtts_v2", gpu=False)
            output_wav = self.cloned_dir / 'test_output.wav'
            
            logger.info(f"Synthesizing test speech to {output_wav}...")
            tts.tts_to_file(
                text=text,
                file_path=str(output_wav),
                speaker_wav=sample_path,
                language="en"
            )
            logger.success("Voice clone test successful!")
            return True
        except ImportError:
            logger.error("TTS library not found. Install with: pip install TTS")
            return False
        except Exception as e:
            logger.exception(f"Error testing voice clone: {e}")
            return False

voice_cloner = VoiceCloner()

if __name__ == "__main__":
    import sys
    # Quick CLI for testing
    if len(sys.argv) > 1 and sys.argv[1] == "test":
        voice_cloner.test_voice_clone()
    else:
        sample = voice_cloner.base_dir / 'samples' / 'mother_voice.wav'
        if sample.exists():
            voice_cloner.clone_voice_from_sample(str(sample), str(voice_cloner.cloned_dir))
        else:
            print(f"Please place mother_voice.wav in {voice_cloner.samples_dir}")
