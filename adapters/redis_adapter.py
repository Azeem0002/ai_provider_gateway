"""Redis implementations for shared cache, idempotency, quota and rate limits."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .settings_adapter import get_gateway_settings
from ..domain.quota import QuotaExceeded, RateLimitExceeded


class CacheBackendError(RuntimeError):
    """A cache backend failed; callers may safely bypass the cache."""


def get_redis_url() -> str:
    return get_gateway_settings().redis_url.strip() or "redis://localhost:6379/0"


def create_redis_client() -> Any:
    try:
        from redis import Redis
    except ImportError as error:
        raise RuntimeError("Install redis to enable the production shared backend") from error
    return Redis.from_url(get_redis_url(), decode_responses=True)


class RedisCache:
    def __init__(self, client: Any | None = None) -> None:
        self.client = client or create_redis_client()

    def get(self, key: str) -> Any | None:
        try:
            value = self.client.get(key)
            return json.loads(value) if value is not None else None
        except Exception as error:
            try:
                from redis.exceptions import RedisError
                if isinstance(error, RedisError):
                    raise CacheBackendError("Redis cache read failed") from error
            except ImportError:
                pass
            if isinstance(error, (json.JSONDecodeError, TypeError)):
                raise CacheBackendError("Redis cache contains an invalid value") from error
            raise

    def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be greater than zero")
        try:
            self.client.setex(key, ttl_seconds, json.dumps(value))
        except Exception as error:
            try:
                from redis.exceptions import RedisError
                if isinstance(error, RedisError):
                    raise CacheBackendError("Redis cache write failed") from error
            except ImportError:
                pass
            if isinstance(error, (TypeError, ValueError)):
                raise CacheBackendError("Cache value is not JSON serializable") from error
            raise

    def delete(self, key: str) -> None:
        self.client.delete(key)


class RedisIdempotencyStore:
    """Redis idempotency store with atomic claim/complete/release operations."""

    _COMPLETE_SCRIPT = """
    local raw = redis.call('GET', KEYS[1])
    if not raw then return 0 end
    local record = cjson.decode(raw)
    if record.status ~= 'in_progress' or record.owner_token ~= ARGV[1] then return 0 end
    local completed = cjson.encode({operation=ARGV[2], status='completed', response=cjson.decode(ARGV[3])})
    redis.call('SET', KEYS[1], completed, 'EX', ARGV[4])
    return 1
    """
    _RELEASE_SCRIPT = """
    local raw = redis.call('GET', KEYS[1])
    if not raw then return 0 end
    local record = cjson.decode(raw)
    if record.status ~= 'in_progress' or record.owner_token ~= ARGV[1] then return 0 end
    return redis.call('DEL', KEYS[1])
    """

    def __init__(self, client: Any | None = None, ttl_seconds: int = 86400) -> None:
        if ttl_seconds < 1:
            raise ValueError("ttl_seconds must be positive")
        self.client = client or create_redis_client()
        self.ttl_seconds = ttl_seconds

    @staticmethod
    def _build_key(operation: str, key: str) -> str:
        if not operation.strip() or not key.strip():
            raise ValueError("operation and idempotency key are required")
        digest = hashlib.sha256(f"{operation}:{key}".encode("utf-8")).hexdigest()
        return f"idempotency:{digest}"

    def get(self, operation: str, key: str) -> Any | None:
        from .idempotency_adapter import IdempotencyRecord
        raw = self.client.get(self._build_key(operation, key))
        if raw is None:
            return None
        data = json.loads(raw)
        return IdempotencyRecord(
            operation=operation, response=data.get("response"),
            status=data.get("status", "completed"), owner_token=data.get("owner_token"),
        )

    def claim(self, operation: str, key: str, owner_token: str) -> bool:
        if not owner_token.strip():
            raise ValueError("owner_token is required")
        value = json.dumps({"operation": operation, "status": "in_progress", "owner_token": owner_token})
        return bool(self.client.set(self._build_key(operation, key), value, ex=self.ttl_seconds, nx=True))

    def complete(self, operation: str, key: str, owner_token: str, response: Any) -> Any:
        from .idempotency_adapter import IdempotencyRecord
        saved = self.client.eval(
            self._COMPLETE_SCRIPT, 1, self._build_key(operation, key), owner_token,
            operation, json.dumps(response), self.ttl_seconds,
        )
        if not saved:
            raise RuntimeError("idempotency claim is missing or owned by another request")
        return IdempotencyRecord(operation=operation, response=response)

    def release(self, operation: str, key: str, owner_token: str) -> bool:
        return bool(self.client.eval(self._RELEASE_SCRIPT, 1, self._build_key(operation, key), owner_token))

    def save(self, operation: str, key: str, response: Any) -> Any:
        from .idempotency_adapter import IdempotencyRecord
        record = IdempotencyRecord(operation=operation, response=response)
        saved = self.client.set(
            self._build_key(operation, key),
            json.dumps({"operation": operation, "status": "completed", "response": response}),
            ex=self.ttl_seconds, nx=True,
        )
        if saved:
            return record
        existing = self.get(operation, key)
        if existing is None or existing.status != "completed":
            raise RuntimeError("cannot overwrite an in-progress idempotency claim")
        return existing


class RedisRateLimiter:
    """Shared fixed-window limiter; one Lua operation enforces each increment."""

    _INCREMENT_SCRIPT = """
    local count = redis.call('INCR', KEYS[1])
    if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
    return count
    """

    def __init__(self, client: Any | None = None) -> None:
        self.client = client or create_redis_client()

    def require(self, provider: str, *, limit: int, window_seconds: float = 60.0) -> None:
        if limit < 1 or window_seconds <= 0:
            raise ValueError("limit and window_seconds must be positive")
        window = max(1, int(window_seconds))
        key = f"ai-rate:{hashlib.sha256(provider.encode()).hexdigest()}:{window}"
        count = int(self.client.eval(self._INCREMENT_SCRIPT, 1, key, window))
        if count > limit:
            raise RateLimitExceeded(f"request rate exceeded for provider {provider}")


class RedisQuotaMonitor:
    """Shared provider usage counter with an atomic optional hard limit."""

    _RECORD_SCRIPT = """
    local current = tonumber(redis.call('GET', KEYS[1]) or '0')
    local amount = tonumber(ARGV[1])
    local limit = tonumber(ARGV[2])
    if limit and current + amount > limit then return -1 end
    return redis.call('INCRBY', KEYS[1], amount)
    """

    def __init__(self, client: Any | None = None) -> None:
        self.client = client or create_redis_client()

    @staticmethod
    def _build_key(provider: str) -> str:
        return f"ai-quota:{hashlib.sha256(provider.encode()).hexdigest()}"

    def record(self, provider: str, amount: int = 1, *, limit: int | None = None) -> int:
        if amount < 0 or (limit is not None and limit < 1):
            raise ValueError("amount must be non-negative and limit must be positive")
        result = int(self.client.eval(
            self._RECORD_SCRIPT, 1, self._build_key(provider), amount, limit or ""
        ))
        if result < 0:
            raise QuotaExceeded(f"usage quota exceeded for provider {provider}")
        return result

    def get_used(self, provider: str) -> int:
        return int(self.client.get(self._build_key(provider)) or 0)

    def get_remaining(self, provider: str, limit: int) -> int:
        if limit < 0:
            raise ValueError("limit cannot be negative")
        return max(0, limit - self.get_used(provider))

    def reset(self, provider: str) -> None:
        self.client.delete(self._build_key(provider))
