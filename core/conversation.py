"""
Core Conversation Manager for Bujji.
Handles user-scoped conversation context and processing.
"""
from config.settings import settings
import json
import asyncio
from loguru import logger
from uuid import uuid4

try:
    from backend.context import ContextBuilder, ContextBuilderConfig
except Exception:
    # fallback import path if package layout differs
    from backend import context as context_module
    ContextBuilder = getattr(context_module, 'ContextBuilder')
    ContextBuilderConfig = getattr(context_module, 'ContextBuilderConfig')

from memory.service import MemoryService
from core.llm_engine import llm

class ConversationManager:
    """Per-user conversation context. Instantiate fresh per request."""
    
    def __init__(self, user_id: str, user_name: str, language: str = 'en', db_session=None):
        self.user_id = user_id
        self.user_name = user_name
        self.preferred_language = language
        self.db_session = db_session
        self.session_id = None
        self.history = []  # loaded from DB
        
    def _build_system_prompt(self, language: str, memories: list = None) -> str:
        memories = memories or []
        try:
            from personality.personality import personality
        except ImportError:
            personality = "You are Bujji, an AI assistant."
            
        context = f"User Name: {self.user_name}\nRecent Memories:\n" + "\n".join([str(m) for m in memories])
        lang_rule = ""
        if language == 'te':
            lang_rule = "Respond in Telugu."
        elif language == 'mixed':
            lang_rule = "Respond in Tanglish (mix of Tamil and English) or Tenglish (mix of Telugu and English) depending on context."
        else:
            lang_rule = "Respond in English."
            
        return f"{personality}\n\nContext:\n{context}\n\nRules:\n{lang_rule}"

    async def get_recent_history(self, limit: int = 20) -> list[dict]:
        # return last `limit` messages (oldest -> newest)
        if self.db_session:
            from sqlalchemy import text
            query = text("SELECT role, content FROM conversations WHERE user_id = :user_id ORDER BY created_at DESC LIMIT :limit")
            result = await self.db_session.execute(query, {"user_id": self.user_id, "limit": limit})
            conversations = result.fetchall() if hasattr(result, 'fetchall') else list(result)
            history = [{"role": row.role, "content": row.content} for row in conversations]
            return list(reversed(history))
        return list(self.history)
        
    async def save_message(self, role: str, content: str, language: str):
        if self.db_session:
            from sqlalchemy import text
            query = text("INSERT INTO conversations (user_id, role, content, language, created_at) VALUES (:user_id, :role, :content, :language, NOW())")
            await self.db_session.execute(query, {"user_id": self.user_id, "role": role, "content": content, "language": language})
            await self.db_session.commit()
        # Keep an in-memory window of last 20 messages
        self.history.append({"role": role, "content": content})
        if len(self.history) > 40:
            self.history = self.history[-40:]

    async def process(self, user_input: str, source: str = 'api') -> tuple[str, str, str]:
        """Process an incoming user input and return (assistant_text, detected_language, session_id)
        This implementation ensures every LLM invocation goes through ContextBuilder.
        """
        # 1. Detect language via preferred setting (STT upstream handles detection in voice loop)
        language = self.preferred_language

        # 2. Load recent history
        recent_history = await self.get_recent_history()

        # 3. Build MemoryService for this user
        mem_svc = MemoryService(self.db_session, str(self.user_id))

        # 4. Build ContextBuilder with system prompt
        system_prompt = self._build_system_prompt(language)
        cfg = ContextBuilderConfig(system_prompt=system_prompt, token_budget=getattr(settings, 'BUJJI_TOKEN_BUDGET', 2048))
        builder = ContextBuilder(mem_svc, cfg)

        # 5. Build prompt via ContextBuilder
        prompt = await builder.build_prompt(user_input, str(self.user_id), recent_history)

        # 6. Call LLM (llm.generate expects prompt string)
        # Use core.llm_engine.llm which wraps Ollama
        try:
            assistant_text = llm.generate(prompt, system=None, stream=False)
        except Exception as e:
            logger.error(f"LLM generation failed: {e}")
            assistant_text = "Sorry, I'm having trouble thinking right now."

        # 7. Save messages to DB and in-memory history
        await self.save_message("user", user_input, language)
        await self.save_message("assistant", assistant_text, language)

        # 8. Save conversation turns into MemoryService as long-term memory (best-effort)
        try:
            # store user utterance and assistant reply as memories
            await mem_svc.add_memory(key=f"utterance:{uuid4()}", value=user_input, category='conversation', importance=3)
            await mem_svc.add_memory(key=f"assistant:{uuid4()}", value=assistant_text, category='conversation', importance=3)
        except Exception as e:
            logger.debug(f"Failed to persist conversation to long-term memory: {e}")

        # 9. Return assistant text, detected language, and a simple session id
        session_id = getattr(self, 'session_id', str(self.user_id))
        return assistant_text, language, session_id


# Backwards compat — used when no user context
class _DefaultConversationManager:
    """Fallback for testing without user auth."""
    def process(self, text: str, source: str = 'voice') -> str:
        return f"Default simulated response to: {text}"

conversation_manager = _DefaultConversationManager()  # legacy singleton
