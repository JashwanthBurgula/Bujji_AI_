"""
tests/test_api_pool.py -- Unit tests for MultiKeyPool (deadlock regression, rotation, cooldown).
"""
from __future__ import annotations

import threading

from llm.api_pool import MultiKeyPool


def _clear_gemini_env(monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEYS", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    for i in range(1, 20):
        monkeypatch.delenv(f"GEMINI_API_KEY_{i}", raising=False)


def test_empty_pool_returns_none_without_deadlock(monkeypatch) -> None:
    """Regression test for CI 6h hang: get_key() must not self-deadlock when no keys exist."""
    _clear_gemini_env(monkeypatch)
    pool = MultiKeyPool(provider="gemini")
    assert pool.pool_size == 0

    result: list[object] = []
    done = threading.Event()

    def _worker() -> None:
        result.append(pool.get_key())
        done.set()

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    assert done.wait(timeout=2.0), "MultiKeyPool.get_key() deadlocked on empty pool!"
    assert result == [None]


def test_round_robin_and_cooldown_failover(monkeypatch) -> None:
    _clear_gemini_env(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEYS", "testkey_alpha_1111,testkey_beta_2222")
    pool = MultiKeyPool(provider="gemini")
    assert pool.pool_size == 2

    first = pool.get_key()
    second = pool.get_key()
    assert first is not None and second is not None
    assert first.key != second.key

    pool.report_rate_limit(first.key, cooldown_s=60.0)
    picked = pool.get_key()
    assert picked is not None
    assert picked.key == second.key


def test_masked_key_and_logs_never_leak_key_substrings(monkeypatch, caplog) -> None:
    """Ensure APIKeyEntry and pool warnings never log any prefix or suffix of API keys."""
    _clear_gemini_env(monkeypatch)
    secret_key = "AIzaSySecretPrefix_UniqueMiddle_9999"
    monkeypatch.setenv("GEMINI_API_KEYS", secret_key)
    pool = MultiKeyPool(provider="gemini")
    entry = pool.get_key()
    assert entry is not None
    assert entry.masked_key == "[REDACTED]"

    with caplog.at_level("WARNING", logger="llm.api_pool"):
        pool.report_rate_limit(secret_key, cooldown_s=60.0)
        pool.get_key()

    logged = " ".join(r.getMessage() for r in caplog.records)
    assert "AIzaSy" not in logged
    assert "9999" not in logged
    assert secret_key not in logged
