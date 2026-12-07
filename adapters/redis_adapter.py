"""Production Redis bindings for shared cache and idempotency contracts.

Redis is optional during local development. Importing this module does not
connect to a server; callers create a client only at application startup.

Analogy: upgrading from a single whiteboard (in-memory cache) to a shared
whiteboard in the office (Redis) that every worker can read and write. You
only plug it in when you have more than one worker, otherwise the whiteboard
is overkill.

Layers touched:
- Boundary: app startup
- Validation: settings/URL
- Orchestration: none
- Core: none
- Persistence: Redis (optional)
- External / OS: redis-py
"""

from __future__ import annotations

import json
from typing import Any
from .settings_adapter import get_gateway_settings


# REUSABLE IN STANDALONE — copy only if the standalone deployment uses Redis.
def get_redis_url() -> str:
    """Return the configured Redis URL without hardcoding deployment details."""
    return get_gateway_settings().redis_url.strip() or "redis://localhost:6379/0"


# REUSABLE IN STANDALONE — copy only with Redis-backed cache/idempotency needs.
def create_redis_client() -> Any:
    """Create a Redis client, failing clearly when the optional dependency is absent."""
    try:
        from redis import Redis
    except ImportError as error:
        raise RuntimeError("Install redis to enable the production shared backend") from error
    return Redis.from_url(get_redis_url(), decode_responses=True)


class RedisCache:
    """Redis implementation of the shared TTL cache contract."""

    def __init__(self, client: Any | None = None) -> None:
        self.client = client or create_redis_client()

    def get(self, key: str) -> Any | None:
        value = self.client.get(key)
        return json.loads(value) if value is not None else None

    def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be greater than zero")
        self.client.setex(key, ttl_seconds, json.dumps(value))

    def delete(self, key: str) -> None:
        self.client.delete(key)


class RedisIdempotencyStore:
    """Atomic Redis-backed store for webhook and command results."""

    def __init__(self, client: Any | None = None, ttl_seconds: int = 86400) -> None:
        self.client = client or create_redis_client()
        self.ttl_seconds = ttl_seconds

    def get(self, operation: str, key: str) -> Any | None:
        value = self.client.get(f"idempotency:{operation}:{key}")
        if value is None:
            return None
        from .idempotency_adapter import IdempotencyRecord
        return IdempotencyRecord(operation=operation, response=json.loads(value))

    def save(self, operation: str, key: str, response: Any) -> Any:
        from .idempotency_adapter import IdempotencyRecord
        record = IdempotencyRecord(operation=operation, response=response)
        saved = self.client.set(
            f"idempotency:{operation}:{key}",
            json.dumps(response),
            ex=self.ttl_seconds,
            nx=True,
        )
        return record if saved else self.get(operation, key)
