"""Real Redis integration tests; skipped when PROJECT_REDIS_URL is not configured."""

from concurrent.futures import ThreadPoolExecutor
import os
from uuid import uuid4

import pytest

pytest.importorskip("redis")
from redis import Redis

from ai_provider_gateway.adapters.redis_adapter import (
    RedisIdempotencyStore,
    RedisQuotaMonitor,
    RedisRateLimiter,
)
from ai_provider_gateway.domain.quota import QuotaExceeded, RateLimitExceeded


@pytest.fixture
def redis_client():
    url = os.getenv("PROJECT_REDIS_URL")
    if not url:
        pytest.skip("PROJECT_REDIS_URL is not configured")
    client = Redis.from_url(url, decode_responses=True)
    try:
        client.ping()
    except Exception as error:
        pytest.skip(f"Redis is unavailable: {error}")
    yield client


def test_redis_idempotency_claim_is_atomic_and_owner_checked(redis_client):
    operation, key = "test", uuid4().hex
    first = RedisIdempotencyStore(redis_client)
    second = RedisIdempotencyStore(redis_client)
    assert first.claim(operation, key, "owner-a")
    assert not second.claim(operation, key, "owner-b")
    with pytest.raises(RuntimeError):
        second.complete(operation, key, "owner-b", {"ok": True})
    second.complete(operation, key, "owner-a", {"ok": True})
    record = first.get(operation, key)
    assert record.status == "completed"
    assert record.response == {"ok": True}


def test_redis_rate_limit_is_shared_across_instances(redis_client):
    provider = f"test-{uuid4().hex}"
    limiters = [RedisRateLimiter(redis_client), RedisRateLimiter(redis_client)]
    with ThreadPoolExecutor(max_workers=10) as pool:
        outcomes = list(pool.map(
            lambda index: _rate_attempt(limiters[index % 2], provider),
            range(10),
        ))
    assert outcomes.count(True) == 3
    assert outcomes.count(False) == 7


def _rate_attempt(limiter, provider):
    try:
        limiter.require(provider, limit=3, window_seconds=60)
        return True
    except RateLimitExceeded:
        return False


def test_redis_quota_limit_is_atomic_across_instances(redis_client):
    provider = f"test-{uuid4().hex}"
    monitors = [RedisQuotaMonitor(redis_client), RedisQuotaMonitor(redis_client)]

    def record(index):
        try:
            return monitors[index % 2].record(provider, limit=4)
        except QuotaExceeded:
            return None

    with ThreadPoolExecutor(max_workers=12) as pool:
        outcomes = list(pool.map(record, range(12)))
    assert sum(value is not None for value in outcomes) == 4
    assert monitors[0].used(provider) == 4
