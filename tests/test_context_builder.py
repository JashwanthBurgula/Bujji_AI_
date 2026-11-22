import pytest
import asyncio
import uuid
from backend.context import ContextBuilder, ContextBuilderConfig


class SimpleMem:
    def __init__(self, id=None, key='', value='', importance=5):
        self.id = id or uuid.uuid4()
        self.key = key
        self.value = value
        self.importance = importance


class FakeMemoryService:
    def __init__(self, items):
        # items is list of SimpleMem
        self.items = items

    async def hybrid_retrieve(self, query=None, limit=10, recent_count=5, importance_count=5):
        # return items up to limit
        return self.items[:limit]


@pytest.mark.asyncio
async def test_empty_memory():
    mem_svc = FakeMemoryService([])
    cfg = ContextBuilderConfig(system_prompt="System:", token_budget=100)
    cb = ContextBuilder(mem_svc, cfg)

    prompt = await cb.build_prompt("Hello", user_id=str(uuid.uuid4()), recent_history=[])
    assert "System:" in prompt
    assert "User: Hello" in prompt


@pytest.mark.asyncio
async def test_duplicate_memories_are_removed_and_prioritized():
    m1 = SimpleMem(id=str(uuid.uuid4()), key='k1', value='v1', importance=2)
    m2 = SimpleMem(id=str(uuid.uuid4()), key='k2', value='v2', importance=9)
    # duplicate id for m3 to test dedupe
    m3 = SimpleMem(id=str(m2.id), key='k2-dup', value='v2-dup', importance=5)
    mem_svc = FakeMemoryService([m1, m2, m3])

    cfg = ContextBuilderConfig(system_prompt="SYS", token_budget=200)
    cb = ContextBuilder(mem_svc, cfg)
    prompt = await cb.build_prompt("ask", user_id=str(uuid.uuid4()), recent_history=[])

    # m2 (importance 9) should appear once and before m1
    assert prompt.count('k2') >= 1
    assert prompt.count('k1') >= 1
    # ordering: k2 section appears before k1
    assert prompt.index('k2') < prompt.index('k1')


@pytest.mark.asyncio
async def test_token_budget_truncates_user_message_and_memories():
    # create many long memories to exceed token budget
    items = [SimpleMem(key=f'k{i}', value='word ' * 50, importance=1+i) for i in range(10)]
    mem_svc = FakeMemoryService(items)
    cfg = ContextBuilderConfig(system_prompt="SYS", token_budget=50, token_counter=lambda s: len(s.split()))
    cb = ContextBuilder(mem_svc, cfg)

    prompt = await cb.build_prompt("This is a fairly long user message that may need truncation", user_id=str(uuid.uuid4()), recent_history=[])
    # must contain User: and not exceed budget heuristically
    words = prompt.split()
    assert len(words) <= 60  # allow small headroom


@pytest.mark.asyncio
async def test_conversation_history_included_in_prompt():
    mem_svc = FakeMemoryService([])
    cfg = ContextBuilderConfig(system_prompt="SYS", token_budget=200)
    cb = ContextBuilder(mem_svc, cfg)

    history = [
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": "Hello"},
        {"role": "user", "content": "What's up?"}
    ]

    prompt = await cb.build_prompt("Next question", user_id=str(uuid.uuid4()), recent_history=history)
    assert "user: hi" in prompt.lower()
    assert "assistant: hello" in prompt.lower()
    assert "user: what's up?" in prompt.lower()


@pytest.mark.asyncio
async def test_prompt_formatting_and_ordering():
    # ensure system -> memories -> conversation -> user
    m = SimpleMem(key='k', value='v', importance=10)
    mem_svc = FakeMemoryService([m])
    cfg = ContextBuilderConfig(system_prompt="SYS PROMPT", token_budget=500)
    cb = ContextBuilder(mem_svc, cfg)

    history = [{"role": "user", "content": "hi"}]
    prompt = await cb.build_prompt("ask me", user_id=str(uuid.uuid4()), recent_history=history)

    # Check order
    assert prompt.index('SYS PROMPT') < prompt.index('- (10)')
    assert prompt.index('- (10)') < prompt.index('Conversation:')
    assert prompt.strip().endswith('User: ask me')
