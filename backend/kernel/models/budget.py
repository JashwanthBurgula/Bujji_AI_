"""Daily token and USD spend tracker enforcing config/kernel.toml spend cap."""

from __future__ import annotations

import threading
from datetime import date


class SpendBudget:
    """Thread-safe daily spend cap tracker (resets automatically on UTC date rollover)."""

    def __init__(self, daily_cap_usd: float = 1.00) -> None:
        self.daily_cap_usd = max(0.0, float(daily_cap_usd))
        self._lock = threading.Lock()
        self._day: date = date.today()
        self._spent_usd: float = 0.0
        self._tokens_used: int = 0

    def _rollover_if_needed(self) -> None:
        today = date.today()
        if today != self._day:
            self._day = today
            self._spent_usd = 0.0
            self._tokens_used = 0

    def can_spend(self, estimated_usd: float = 0.0) -> bool:
        with self._lock:
            self._rollover_if_needed()
            return (self._spent_usd + max(0.0, estimated_usd)) <= self.daily_cap_usd

    def record(self, *, tokens: int = 0, cost_usd: float = 0.0) -> None:
        with self._lock:
            self._rollover_if_needed()
            self._tokens_used += max(0, int(tokens))
            self._spent_usd += max(0.0, float(cost_usd))

    @property
    def spent_usd(self) -> float:
        with self._lock:
            self._rollover_if_needed()
            return round(self._spent_usd, 6)

    @property
    def tokens_used(self) -> int:
        with self._lock:
            self._rollover_if_needed()
            return self._tokens_used
