from pydantic_settings import BaseSettings
from pathlib import Path

class Settings(BaseSettings):
    BUJJI_DIR: Path = Path('D:/Bujji_AI')
    
    # Bujji Configuration
    BUJJI_NAME: str = 'Bujji'
    OWNER_NAME: str = 'Jashwanth'
    WAKE_WORD: str = 'bujji'

    # LLM Settings
    OLLAMA_HOST: str = 'http://localhost:11434'
    OLLAMA_MODEL: str = 'qwen2.5:7b'
    OLLAMA_FALLBACK_MODEL: str = 'llama3.1:8b'

    # Voice Settings
    VOICE_SAMPLE_PATH: str = 'voice/samples/mother_voice.wav'
    VOICE_LANGUAGE: str = 'te'
    TTS_MODEL: str = 'tts_models/multilingual/multi-dataset/xtts_v2'

    # Whisper Settings
    WHISPER_MODEL: str = 'medium'
    WHISPER_DEVICE: str = 'cpu'

    # Database
    DB_PATH: str = 'database/bujji.db'
    CHROMA_PATH: str = 'database/chroma'

    # Web UI
    UI_HOST: str = '127.0.0.1'
    UI_PORT: int = 8000

    # Windows Paths
    USER_NAME: str = 'Jashwanth'
    DESKTOP_PATH: str = 'C:/Users/Jashwanth/Desktop'
    DOWNLOADS_PATH: str = 'C:/Users/Jashwanth/Downloads'
    DOCUMENTS_PATH: str = 'C:/Users/Jashwanth/Documents'

    # Features
    Enable_WAKE_WORD: bool = True
    ENABLE_VOICE_INPUT: bool = True
    ENABLE_VOICE_OUTPUT: bool = True
    DEBUG: bool = False
    bujji_core_enabled: bool = False
    cloud_intent_parsing: bool = False

    # Privacy & Memory Exclusions (Decision D3, ADR-008)
    gemini_excluded_memory_categories: list[str] = ["contacts", "relationships"]
    include_relationships_in_cloud: bool = False

    def get_effective_gemini_excluded_categories(self) -> list[str]:
        if self.include_relationships_in_cloud:
            return [c for c in self.gemini_excluded_memory_categories if c != "relationships"]
        return list(self.gemini_excluded_memory_categories)
    
    # --- Database and Auth (Loaded from environment) ---
    DATABASE_URL: str = 'postgresql+asyncpg://postgres:postgres@localhost:5432/bujji_ai'
    DATABASE_URL_SYNC: str = 'postgresql://postgres:postgres@localhost:5432/bujji_ai'
    JWT_SECRET_KEY: str = 'change-this-jwt-secret-in-production'
    JWT_ALGORITHM: str = 'HS256'
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 10080  # 7 days
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 30
    ADMIN_SECRET_KEY: str = 'change-this-admin-key-in-production'  # for creating user accounts
    API_HOST: str = '0.0.0.0'
    API_PORT: int = 8000
    ENABLE_LAN_DISCOVERY: bool = True
    CORS_ORIGINS: list = ['*']

    @property
    def full_db_path(self) -> Path:
        path = Path(self.DB_PATH)
        return path if path.is_absolute() else self.BUJJI_DIR / path

    @property
    def full_chroma_path(self) -> Path:
        path = Path(self.CHROMA_PATH)
        return path if path.is_absolute() else self.BUJJI_DIR / path
        
    @property
    def full_voice_sample_path(self) -> Path:
        path = Path(self.VOICE_SAMPLE_PATH)
        return path if path.is_absolute() else self.BUJJI_DIR / path

    model_config = {
        "env_file": [
            str(Path(__file__).resolve().parent.parent / "backend" / ".env"),
            str(Path(__file__).resolve().parent.parent / ".env"),
            ".env",
        ],
        "extra": "ignore"
    }

settings = Settings()
