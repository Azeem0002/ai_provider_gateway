"""Small in-process quota and rate controls for external provider adapters.

Analogy: a turnstile at an amusement park. SlidingWindowRateLimiter is the
turnstile that lets only N people through per minute; QuotaMonitor is the
counter that tracks how many rode today. Both are per-process (single
whiteboard), so they do not enforce limits across multiple workers — use Redis
for that.

Layers touched:
- Boundary: none
- Validation: limit/window positivity
- Orchestration: none
- Core: none
- Persistence: in-memory (thread-locked)
- External / OS: monotonic clock
"""

from __future__ import annotations

from collections import defaultdict, deque
from threading import Lock
from time import monotonic


class RateLimitExceeded(RuntimeError):
    """Raised when a provider's configured request rate is exhausted."""


class SlidingWindowRateLimiter:
    """Bound calls per provider over a rolling time window."""

    def __init__(self) -> None:
        self._calls: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def allow(self, provider: str, *, limit: int, window_seconds: float = 60.0) -> bool:
        if limit < 1 or window_seconds <= 0:
            raise ValueError("limit and window_seconds must be positive")
        now = monotonic()
        with self._lock:
            calls = self._calls[provider]
            while calls and now - calls[0] >= window_seconds:
                calls.popleft()
            if len(calls) >= limit:
                return False
            calls.append(now)
            return True

    def require(self, provider: str, *, limit: int, window_seconds: float = 60.0) -> None:
        if not self.allow(provider, limit=limit, window_seconds=window_seconds):
            raise RateLimitExceeded(f"request rate exceeded for provider {provider}")


class QuotaMonitor:
    """Track local provider usage against optional configured request budgets."""

    def __init__(self) -> None:
        self._used: dict[str, int] = defaultdict(int)
        self._lock = Lock()

    def record(self, provider: str, amount: int = 1) -> int:
        if amount < 0:
            raise ValueError("amount cannot be negative")
        with self._lock:
            self._used[provider] += amount
            return self._used[provider]

    def used(self, provider: str) -> int:
        with self._lock:
            return self._used[provider]

    def remaining(self, provider: str, limit: int) -> int:
        if limit < 0:
            raise ValueError("limit cannot be negative")
        return max(0, limit - self.used(provider))

    def reset(self, provider: str) -> None:
        with self._lock:
            self._used.pop(provider, None)
