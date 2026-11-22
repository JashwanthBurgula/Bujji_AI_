"""
Sample 3: Async race condition.
Multiple asynchronous workers read, modify, and write shared state without a lock.
"""
import asyncio

shared_counter: dict[str, int] = {"count": 0}


async def increment_counter(worker_id: int) -> None:
    # BUG: Concurrent read-modify-write on shared_counter without asyncio.Lock
    current = shared_counter["count"]
    await asyncio.sleep(0.01)  # Context switch simulates async I/O
    shared_counter["count"] = current + 1


async def run_workers(n: int = 10) -> int:
    tasks = [increment_counter(i) for i in range(n)]
    await asyncio.gather(*tasks)
    return shared_counter["count"]
