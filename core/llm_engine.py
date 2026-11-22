import ollama
from loguru import logger
from typing import Generator, List, Dict
try:
    from config.settings import settings
except ImportError:
    # Fallback for testing without config
    class DummySettings:
        OLLAMA_MODEL = "qwen2.5:7b"
        OLLAMA_HOST = "http://localhost:11434"
        EMBED_MODEL = "nomic-embed-text"
    settings = DummySettings()

class LLMEngine:
    def __init__(self):
        self.model = getattr(settings, "OLLAMA_MODEL", "qwen2.5:7b")
        self.embed_model = getattr(settings, "EMBED_MODEL", "nomic-embed-text")
        try:
            self.client = ollama.Client(host=getattr(settings, "OLLAMA_HOST", "http://localhost:11434"))
            self.is_connected = self.is_available()
            if self.is_connected:
                logger.info(f"LLMEngine initialized with model: {self.model}")
            else:
                logger.warning("Ollama is not running or accessible.")
        except Exception as e:
            logger.error(f"Failed to initialize LLMEngine: {e}")
            self.is_connected = False

    def generate(self, prompt: str, system: str = None, stream: bool = True) -> str | Generator:
        if not self.is_connected:
            return "Error: Ollama is not connected."
        
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        return self.generate_with_history(messages, stream=stream)

    def generate_with_history(self, messages: List[Dict], stream: bool = True) -> str | Generator:
        try:
            response = self.client.chat(
                model=self.model,
                messages=messages,
                stream=stream
            )
            if stream:
                def generator():
                    for chunk in response:
                        yield chunk['message']['content']
                return generator()
            else:
                return response['message']['content']
        except Exception as e:
            logger.error(f"Error during generation: {e}")
            return f"Generation error: {str(e)}"

    def embed(self, text: str) -> List[float]:
        try:
            response = self.client.embeddings(model=self.embed_model, prompt=text)
            return response.get('embedding', [])
        except Exception as e:
            logger.error(f"Error generating embeddings: {e}")
            return []

    def detect_language(self, text: str) -> str:
        prompt = f"Detect the language of the following text. Respond strictly with 'en' for English, 'te' for Telugu, or 'mixed' for a mix of both or Tanglish. Do not include any other text.\n\nText: {text}"
        try:
            response = self.client.generate(model=self.model, prompt=prompt, stream=False)
            lang = response['response'].strip().lower()
            if lang in ['en', 'te', 'mixed']:
                return lang
            return 'mixed' # default fallback
        except Exception as e:
            logger.error(f"Error detecting language: {e}")
            return 'en'

    def is_available(self) -> bool:
        try:
            # A simple call to check if the server is responsive
            self.client.list()
            return True
        except Exception as e:
            return False

    def get_available_models(self) -> List[str]:
        try:
            models_info = self.client.list()
            return [model['name'] for model in models_info.get('models', [])]
        except Exception as e:
            logger.error(f"Error getting models: {e}")
            return []

llm = LLMEngine()
