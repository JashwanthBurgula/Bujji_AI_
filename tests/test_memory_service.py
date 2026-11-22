import asyncio
import uuid
import pytest
from unittest.mock import AsyncMock, MagicMock

from memory.service import MemoryService


class FakeSemantic:
    def __init__(self):
        # id -> (text, metadata)
        self.store = {}

    def add(self, text, metadata=None, doc_id=None):
        _id = str(doc_id or uuid.uuid4())
        self.store[_id] = {"text": text, "metadata": metadata or {}}
        return True

    def delete(self, doc_id):
        self.store.pop(str(doc_id), None)
        return True

    def search(self, query, limit=5):
        # simple semantic "search": return up to `limit` items in insertion order
        ids = list(self.store.keys())[:limit]
        docs = [self.store[i]["text"] for i in ids]
        metadatas = [self.store[i]["metadata"] for i in ids]
        distances = [0.1 + idx * 0.01 for idx in range(len(ids))]
        return [{"id": ids[i], "text": docs[i], "metadata": metadatas[i], "distance": distances[i]} for i in range(len(ids))]


class FakeDB:
    def __init__(self):
        # id -> memory-like object
        self.store = {}

    async def add(self, mem):
        # ensure id exists
        if not getattr(mem, "id", None):
            mem.id = uuid.uuid4()
        self.store[str(mem.id)] = mem

    async def commit(self):
        pass

    async def refresh(self, mem):
        # no-op
        pass

    # Generic execute handler used by MemoryService for a few operations in tests
    async def execute(self, query, params=None):
        class R:
            def __init__(self, rows=None, rowcount=0):
                self._rows = rows or []
                self.rowcount = rowcount

            def scalars(self):
                class S:
                    def __init__(self, rows):
                        self._rows = rows

                    def all(self):
                        return self._rows

                return S(self._rows)

            def scalar_one(self):
                if not self._rows:
                    return None
                return self._rows[0]

            def scalar_one_or_none(self):
                return self._rows[0] if self._rows else None

            def fetchall(self):
                return self._rows

        # Simple heuristics based on string of query to decide behavior
        q = str(query).lower()
        # count
        if "count(" in q:
            return R(rows=[len(self.store)])
        # delete with IN (...) -> delete ids
        if "delete" in q and "in (" in q:
            # try to extract uuids from the query string (very heuristic)
            import re
            ids = re.findall(r"'([0-9a-f\-]{36})'", str(query))
            deleted = 0
            rows = []
            for i in ids:
                if i in self.store:
                    self.store.pop(i)
                    deleted += 1
            return R(rows=[], rowcount=deleted)
        # simple select by id IN (...) -> return matching
        if "in (" in q and "select" in q:
            import re
            ids = re.findall(r"'([0-9a-f\-]{36})'", str(query))
            rows = [self.store[i] for i in ids if i in self.store]
            return R(rows=rows)
        # select recent or importance queries -> return top N
        if "order by" in q and "importance" in q:
            # return sorted by importance desc
            rows = sorted(self.store.values(), key=lambda m: getattr(m, 'importance', 0), reverse=True)
            return R(rows=rows)
        if "order by" in q and "created_at" in q:
            rows = sorted(self.store.values(), key=lambda m: getattr(m, 'created_at', None), reverse=True)
            return R(rows=rows)
        # fallback: return all
        return R(rows=list(self.store.values()))


class SimpleMem:
    def __init__(self, key, value, category='fact', importance=5, tags=None, created_at=None):
        self.id = uuid.uuid4()
        self.user_id = uuid.uuid4()
        self.key = key
        self.value = value
        self.category = category
        self.importance = importance
        self.tags = tags or []
        self.created_at = created_at


@pytest.mark.asyncio
async def test_add_memory_syncs_to_db_and_chroma():
    db = FakeDB()
    sem = FakeSemantic()

    # Create service and inject fakes
    svc = MemoryService(db, str(uuid.uuid4()))
    svc._semantic = sem

    mem = await svc.add_memory('favorite_coffee', 'Cappuccino', importance=8, tags=['drink'])

    # DB should contain the memory
    assert str(mem.id) in db.store
    stored = db.store[str(mem.id)]
    assert stored.key == 'favorite_coffee'
    assert stored.value == 'Cappuccino'

    # Semantic store should have been populated with memory_id metadata
    # wait a tiny bit for background task to run (semantic add is in thread)
    await asyncio.sleep(0.1)
    # our FakeSemantic stores by doc_id == mem.id as str
    assert str(mem.id) in sem.store
    assert 'Cappuccino' in sem.store[str(mem.id)]['text']


@pytest.mark.asyncio
async def test_update_memory_syncs_to_chroma_and_db():
    db = FakeDB()
    sem = FakeSemantic()
    user_id = str(uuid.uuid4())
    svc = MemoryService(db, user_id)
    svc._semantic = sem

    # create initial memory object and insert into fake DB
    mem = SimpleMem('k1', 'v1', importance=3)
    mem.user_id = user_id
    db.store[str(mem.id)] = mem

    # Patch db.execute to return this mem for select
    async def fake_execute(q, params=None):
        class R:
            def scalar_one_or_none(self):
                return mem
        return R()

    db.execute = fake_execute

    updated = await svc.update_memory(mem.id, value='v2', importance=7)
    assert updated is not None
    assert updated.value == 'v2'
    assert updated.importance == 7

    # semantic should be updated (added with new text)
    await asyncio.sleep(0.05)
    assert str(mem.id) in sem.store
    assert 'v2' in sem.store[str(mem.id)]['text']


@pytest.mark.asyncio
async def test_delete_memory_deletes_db_and_semantic():
    db = FakeDB()
    sem = FakeSemantic()
    user_id = str(uuid.uuid4())
    svc = MemoryService(db, user_id)
    svc._semantic = sem

    mem = SimpleMem('to_del', 'bye')
    mem.user_id = user_id
    db.store[str(mem.id)] = mem
    # add to semantic
    sem.add("to_del: bye", {}, doc_id=str(mem.id))

    # Make db.execute for delete return rowcount 1
    async def fake_execute(q, params=None):
        class R:
            rowcount = 1
        # Also remove from db.store as delete
        db.store.pop(str(mem.id), None)
        return R()

    db.execute = fake_execute

    ok = await svc.delete_memory(mem.id)
    assert ok
    # DB should not have the mem
    assert str(mem.id) not in db.store
    # Semantic should be cleaned
    assert str(mem.id) not in sem.store


@pytest.mark.asyncio
async def test_prune_behaviour_removes_low_importance_and_oldest():
    db = FakeDB()
    sem = FakeSemantic()
    user_id = str(uuid.uuid4())
    svc = MemoryService(db, user_id)
    svc._semantic = sem

    # create 10 memories with varying importance
    import datetime
    now = datetime.datetime.utcnow()
    for i in range(10):
        m = SimpleMem(f'k{i}', f'v{i}', importance=(i % 5))
        m.user_id = user_id
        m.created_at = now
        db.store[str(m.id)] = m
        sem.add(f"{m.key}: {m.value}", {"category": m.category, "importance": m.importance}, doc_id=str(m.id))

    # set cap to 5 and prune
    removed = await svc.prune_memories(max_items=5)
    assert removed == 5
    # semantic should not contain any of the removed ids
    assert len(sem.store) == 5


@pytest.mark.asyncio
async def test_hybrid_retrieve_ranks_and_deduplicates():
    db = FakeDB()
    sem = FakeSemantic()
    user_id = str(uuid.uuid4())
    svc = MemoryService(db, user_id)
    svc._semantic = sem

    # prepare db: high importance and recent items
    import datetime
    now = datetime.datetime.utcnow()
    # high importance
    hi = SimpleMem('hi', 'important', importance=10)
    hi.user_id = user_id
    hi.created_at = now
    db.store[str(hi.id)] = hi
    # recent
    rec = SimpleMem('rec', 'recent', importance=2)
    rec.user_id = user_id
    rec.created_at = now
    db.store[str(rec.id)] = rec
    # semantic items
    s1 = SimpleMem('s1', 'sem1', importance=4)
    s1.user_id = user_id
    db.store[str(s1.id)] = s1
    sem.add(f"{s1.key}: {s1.value}", {"category": s1.category, "importance": s1.importance}, doc_id=str(s1.id))

    # hybrid retrieve should include semantic item, high importance, and recent
    results = await svc.hybrid_retrieve(query='anything', limit=5, recent_count=2, importance_count=2)
    ids = [str(m.id) for m in results]
    assert str(s1.id) in ids
    assert str(hi.id) in ids
    assert str(rec.id) in ids
    # deduplication: ensure unique
    assert len(ids) == len(set(ids))


@pytest.mark.asyncio
async def test_failure_handling_chroma_unavailable_falls_back_to_sql():
    db = FakeDB()
    user_id = str(uuid.uuid4())
    svc = MemoryService(db, user_id)
    # No semantic available
    svc._semantic = None

    # populate DB
    m = SimpleMem('x', 'y', importance=5)
    m.user_id = user_id
    db.store[str(m.id)] = m

    results = await svc.hybrid_retrieve(query='x', limit=5)
    # should return at least the high-importance or recent
    assert any(getattr(r, 'key', None) == 'x' for r in results)


@pytest.mark.asyncio
async def test_concurrent_adds_are_handled():
    db = FakeDB()
    sem = FakeSemantic()
    user_id = str(uuid.uuid4())
    svc = MemoryService(db, user_id)
    svc._semantic = sem

    async def add_item(i):
        await svc.add_memory(f'k{i}', f'v{i}', importance=3)

    await asyncio.gather(*[add_item(i) for i in range(20)])

    # all items present in DB
    assert len(db.store) == 20
    # semantic store should have 20 entries (allow small wait)
    await asyncio.sleep(0.2)
    assert len(sem.store) == 20
