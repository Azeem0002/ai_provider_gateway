"""Local quota primitives and their shared exception contracts."""

from __future__ import annotations

from collections import defaultdict, deque
from threading import Lock
from time import monotonic

from .validation import (
    validate_quota_record,
    validate_rate_window,
    validate_remaining_limit,
)


class RateLimitExceeded(RuntimeError):
    """Raised when a provider's configured request rate is exhausted."""


class QuotaExceeded(RuntimeError):
    """Raised when a provider's configured usage budget is exhausted."""


# SECURITY TYPE: provider-abuse and spend-rate control; this is process-local, not user authorization.
class SlidingWindowRateLimiter:
    """Thread-safe, process-local rolling-window limiter for development."""

    def __init__(self) -> None:
        self._calls: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def allow(self, provider: str, *, limit: int, window_seconds: float = 60.0) -> bool:
        validate_rate_window(limit=limit, window_seconds=window_seconds)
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
    """Thread-safe process-local usage counter with optional atomic limit."""

    def __init__(self) -> None:
        self._used: dict[str, int] = defaultdict(int)
        self._lock = Lock()

    def record(self, provider: str, amount: int = 1, *, limit: int | None = None) -> int:
        validate_quota_record(amount=amount, limit=limit)
        with self._lock:
            current = self._used[provider]
            if limit is not None and current + amount > limit:
                raise QuotaExceeded(f"usage quota exceeded for provider {provider}")
            self._used[provider] = current + amount
            return self._used[provider]

    def get_used(self, provider: str) -> int:
        with self._lock:
            return self._used[provider]

    def get_remaining(self, provider: str, limit: int) -> int:
        validate_remaining_limit(limit)
        return max(0, limit - self.get_used(provider))

    def reset(self, provider: str) -> None:
        with self._lock:
            self._used.pop(provider, None)
