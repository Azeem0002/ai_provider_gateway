"""Shared TTL cache contract for project_rm.

Analogy: a sticky note on the fridge. You write a fact once, give it an
expiry date, and anyone who asks reads the note instead of re-cooking the
answer. When the note expires, the next caller recomputes and rewrites it.

Layers touched:
- Boundary: none
- Validation: key/value types
- Orchestration: none
- Core: none
- Persistence: in-memory TTL store (RLock)
- External / OS: none (Redis binding is separate)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import RLock
from typing import Protocol
from typing import Any
from .settings_adapter import get_gateway_settings


class CacheAdapter(Protocol):
    """Cache boundary used by applications, not business logic."""

    def get(self, key: str) -> Any | None: ...
    def set(self, key: str, value: Any, ttl_seconds: int) -> None: ...
    def delete(self, key: str) -> None: ...


@dataclass
class _CacheEntry:
    value: Any
    expires_at: datetime


class InMemoryCache:
    """Thread-safe TTL cache for local development and deterministic tests."""

    def __init__(self) -> None:
        self._entries: dict[str, _CacheEntry] = {}
        self._lock = RLock()

    def get(self, key: str) -> Any | None:
        with self._lock:
            entry = self._entries.get(key)
            # Miss: nothing stored for this key.
            if entry is None:
                return None
            # Expired: drop the stale entry and report a miss so callers recompute.
            if entry.expires_at <= datetime.now(timezone.utc):
                self._entries.pop(key, None)
                return None
            return entry.value

    def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        # A non-positive TTL would store an already-expired entry; reject it.
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be greater than zero")
        with self._lock:
            # Store the value plus an absolute expiry time (now + ttl).
            self._entries[key] = _CacheEntry(value, datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds))

    def delete(self, key: str) -> None:
        with self._lock:
            self._entries.pop(key, None)


# REUSABLE IN STANDALONE — copy if local caching is useful; do not treat this
# cache as the standalone app's durable subscription or business database.
def create_cache_adapter() -> CacheAdapter:
    """Select Redis in production configuration and memory locally."""
    # Cross-worker cache coherency needs Redis; memory is intentionally only
    # a local-development fallback and must not hold durable business state.
    if get_gateway_settings().redis_url.strip():
        from .redis_adapter import RedisCache
        return RedisCache()
    return InMemoryCache()


# STANDALONE IF NON-DURABLE CACHING IS ADOPTED — this factory copies unchanged
# only when a standalone app actually benefits from non-durable cached data.
# It is not a database replacement. An MVP may omit the entire cache module.
