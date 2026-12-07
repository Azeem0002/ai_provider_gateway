"""Shared idempotency boundary for retried commands and webhooks.

Analogy: a receipt book that remembers the first completed result for a key.
It can return that saved result on a later read, but it does not reserve a key
or serialize work between a separate get() and save(); callers needing that
guarantee must claim atomically at their persistence boundary.

Layers touched:
- Boundary: HTTP/webhook callers
- Validation: key shape
- Orchestration: claim/execute/release
- Core: none
- Persistence: in-memory store (RLock)
- External / OS: none
"""

from __future__ import annotations

from dataclasses import dataclass
from threading import RLock
from typing import Any
from .settings_adapter import get_gateway_settings


@dataclass(frozen=True)
class IdempotencyRecord:
    """Stored result for one request key and one operation scope."""

    operation: str
    response: Any


class InMemoryIdempotencyStore:
    """Local implementation; production should use Redis or SQL."""

    def __init__(self) -> None:
        self._records: dict[tuple[str, str], IdempotencyRecord] = {}
        self._lock = RLock()

    def get(self, operation: str, key: str) -> IdempotencyRecord | None:
        # Protect concurrent access to the in-memory mapping. The lock covers
        # this operation only; it does not span a caller's get/execute/save flow.
        with self._lock:
            # Tuple key scopes the result to (operation, key) so the same key
            # reused by two different operations does not collide.
            return self._records.get((operation, key))

    def save(self, operation: str, key: str, response: Any) -> IdempotencyRecord:
        # Reject blank inputs early; an empty key would match every blank key.
        if not operation.strip() or not key.strip():
            raise ValueError("operation and idempotency key are required")
        with self._lock:
            # Preserve the first completed response for this key. This does
            # not prevent two concurrent callers from executing before either saves.
            existing = self._records.get((operation, key))
            if existing is not None:
                return existing
            record = IdempotencyRecord(operation, response)
            self._records[(operation, key)] = record
            return record


# REUSABLE IN STANDALONE — copy if the local app receives retried webhooks or
# commands. Redis remains optional; memory is only safe for one local process.
def create_idempotency_store() -> Any:
    """Select shared Redis storage when deployment configuration enables it."""
    # Redis is shared across workers, which is required when two webhook/API
    # processes can receive the same idempotency key concurrently.
    if get_gateway_settings().redis_url.strip():
        from .redis_adapter import RedisIdempotencyStore
        return RedisIdempotencyStore()
    return InMemoryIdempotencyStore()


# STANDALONE IF WEBHOOKS OR RETRYABLE COMMANDS ARE ADOPTED — copy this factory when the
# standalone receives provider webhooks or retryable commands. For multiple
# processes, configure Redis; in-memory records cannot prevent duplicates
# delivered to a different worker/process.
