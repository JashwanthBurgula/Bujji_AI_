"""LLM package — Gemini (default), Ollama, and legacy providers."""
from llm.config import load_llm_config
from llm.factory import create_llm

__all__ = ["create_llm", "load_llm_config", "GeminiLLM", "OllamaLLM"]


def __getattr__(name: str):
    if name == "GeminiLLM":
        from llm.gemini import GeminiLLM
        return GeminiLLM
    if name == "OllamaLLM":
        from llm.ollama_llm import OllamaLLM
        return OllamaLLM
    if name == "ExperientialLLM":
        from llm.experiential import ExperientialLLM
        return ExperientialLLM
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
