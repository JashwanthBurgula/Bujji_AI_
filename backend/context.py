from typing import List, Callable, Optional
from dataclasses import dataclass
from loguru import logger

# MemoryService is expected to provide hybrid_retrieve(user_query, ...)-> list[Memory]
# Memory objects should have attributes: id, key, value, importance, created_at


@dataclass
class ContextBuilderConfig:
    system_prompt: str
    token_budget: int = 2048
    # token_counter: function that returns approximate token count for a string
    token_counter: Callable[[str], int] = lambda s: len(s.split())
    max_memories: int = 20
    max_recent_messages: int = 10


class ContextBuilder:
    def __init__(self, memory_service, config: ContextBuilderConfig, episodic_service=None):
        self.memory_service = memory_service
        self.config = config
        self.episodic_service = episodic_service

    async def build_prompt(self, user_message: str, user_id: str, recent_history: List[dict]) -> str:
        """Construct a prompt for the LLM (Ollama).

        Steps:
         - Start with system prompt
         - Fetch candidate memories via memory_service.hybrid_retrieve(user_message)
         - Deduplicate memories by memory id
         - Prioritize by importance (descending)
         - Append memories until token budget permits
         - Append recent conversation (most recent first) until budget
         - Append current user message
        """
        cfg = self.config
        token = cfg.token_counter

        # Base with system prompt
        parts: List[str] = []
        used_tokens = 0

        parts.append(cfg.system_prompt)
        used_tokens += token(cfg.system_prompt)

        # Fetch memories
        memories = []
        try:
            memories = await self.memory_service.hybrid_retrieve(query=user_message, limit=cfg.max_memories)
        except Exception as e:
            logger.debug(f"Memory service hybrid_retrieve failed: {e}")
            memories = []

        # Deduplicate by id and prioritize by importance
        seen = set()
        unique_memories = []
        for m in memories:
            mid = str(getattr(m, 'id', getattr(m, 'key', None)))
            if mid in seen:
                continue
            seen.add(mid)
            unique_memories.append(m)

        # Sort by importance desc
        unique_memories.sort(key=lambda m: getattr(m, 'importance', 0), reverse=True)

        # Add memories texts until budget
        mem_texts = []
        for m in unique_memories:
            text = f"- ({getattr(m, 'importance', 0)}) {getattr(m, 'key', '')}: {getattr(m, 'value', '')}"
            tcount = token(text)
            if used_tokens + tcount >= cfg.token_budget:
                break
            mem_texts.append(text)
            used_tokens += tcount

        if mem_texts:
            parts.append("Relevant memories:")
            parts.extend(mem_texts)

        # Optionally include episodic memory summaries in future; placeholder
        if self.episodic_service is not None:
            try:
                # Episodic retrieval is optional and must be implemented by episodic_service
                episodes = await getattr(self.episodic_service, 'get_recent', lambda *_: [])()
                for ep in episodes:
                    ep_text = f"Episode: {ep.get('summary', '')}"
                    tcount = token(ep_text)
                    if used_tokens + tcount >= cfg.token_budget:
                        break
                    parts.append(ep_text)
                    used_tokens += tcount
            except Exception as e:
                logger.debug(f"Episodic retrieval failed: {e}")

        # Include recent conversation (oldest -> newest so context reads naturally)
        # recent_history expected as list of dicts with 'role' and 'content'
        # We'll include up to max_recent_messages messages
        if recent_history:
            # ensure chronological order
            recent = recent_history[-cfg.max_recent_messages:]
            conv_texts = []
            for msg in recent:
                entry = f"{msg.get('role','user')}: {msg.get('content','')}"
                tcount = token(entry)
                if used_tokens + tcount >= cfg.token_budget:
                    break
                conv_texts.append(entry)
                used_tokens += tcount
            if conv_texts:
                parts.append("Conversation:")
                parts.extend(conv_texts)

        # Finally append current user message
        user_entry = f"User: {user_message}"
        if used_tokens + token(user_entry) >= cfg.token_budget:
            # If we don't have headroom, truncate the user message to fit
            allowed = max(0, cfg.token_budget - used_tokens - 1)
            if allowed <= 0:
                # As a last resort, return a minimal prompt with system prompt and a short user line
                return cfg.system_prompt + "\nUser: [message truncated due to token budget]"
            # Truncate words
            tokens = user_message.split()
            truncated = ' '.join(tokens[:allowed])
            user_entry = f"User: {truncated}"
        parts.append(user_entry)

        # Join parts with double newline for readability
        prompt = "\n\n".join(parts)
        return prompt
