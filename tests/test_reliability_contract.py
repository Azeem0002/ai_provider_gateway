import logging
import time

import pytest

from ai_provider_gateway.adapters.cache_adapter import InMemoryCache
from ai_provider_gateway.adapters.idempotency_adapter import InMemoryIdempotencyStore
from ai_provider_gateway.adapters.observability_adapter import get_correlation_id, observe_operation
from ai_provider_gateway.adapters.queue_adapter import DomainEvent, InMemoryEventQueue
import ai_provider_gateway.adapters.incident_response_adapter as incident_response_adapter
from ai_provider_gateway.adapters.incident_response_adapter import is_path_allowed_during_lockdown, is_emergency_lockdown_enabled
from ai_provider_gateway.adapters.security_adapter import SlidingWindowRateLimiter, redact_secrets, require_request_id


def test_cache_and_idempotency_contracts() -> None:
    cache = InMemoryCache()
    cache.set("key", "value", 60)
    assert cache.get("key") == "value"

    store = InMemoryIdempotencyStore()
    first = store.save("payment", "request-1", {"status": "ok"})
    second = store.save("payment", "request-1", {"status": "different"})
    assert first == second
    assert store.get("payment", "request-1") == first

    # The in-memory store preserves the first saved result, but it does not
    # claim a key across a caller's separate get/execute/save sequence.
    with pytest.raises(ValueError):
        store.save(" ", "request-2", {})


def test_queue_security_and_observability_contracts() -> None:
    queue = InMemoryEventQueue()
    queue.publish(DomainEvent("lead.created", {"id": "1"}, "event-1"))
    assert queue.receive().name == "lead.created"
    assert redact_secrets({"token": "secret", "name": "safe"})["token"] == "[REDACTED]"
    assert require_request_id("request-1") == "request-1"

    limiter = SlidingWindowRateLimiter(limit=1, window_seconds=60)
    assert limiter.allow("user-1")
    assert not limiter.allow("user-1")
    with observe_operation(logging.getLogger("test"), "test.operation"):
        assert get_correlation_id()


def test_rate_limiter_uses_one_shared_redis_counter_when_configured() -> None:
    """Multiple API workers must consult the same production rate-limit state."""
    class FakeRedis:
        def __init__(self) -> None:
            self.counts: dict[str, int] = {}
            self.expirations: dict[str, int] = {}

        def incr(self, key: str) -> int:
            self.counts[key] = self.counts.get(key, 0) + 1
            return self.counts[key]

        def expire(self, key: str, seconds: int) -> None:
            self.expirations[key] = seconds

    limiter = SlidingWindowRateLimiter(limit=1, window_seconds=60)
    fake_redis = FakeRedis()
    limiter._redis_client = fake_redis

    assert limiter.allow("user-1")
    assert not limiter.allow("user-1")
    assert fake_redis.expirations


def test_emergency_lockdown_is_explicit_and_keeps_only_health_available(monkeypatch) -> None:
    monkeypatch.setenv("PROJECT_EMERGENCY_LOCKDOWN", "yes")
    assert is_emergency_lockdown_enabled()
    assert is_path_allowed_during_lockdown("/health")
    assert not is_path_allowed_during_lockdown("/billing/checkout")


def test_incident_alert_sends_minimal_payload_and_deduplicates(monkeypatch) -> None:
    """An incident notification contains no secrets and avoids alert storms."""
    captured: list[dict] = []

    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

    def capture_request(url: str, *, json: dict, timeout: int):
        del url, timeout
        captured.append(json)
        return FakeResponse()

    monkeypatch.setenv("PROJECT_INCIDENT_ALERT_WEBHOOK", "https://alerts.example/owner")
    monkeypatch.setattr(incident_response_adapter.httpx, "post", capture_request)
    incident_response_adapter._last_alert_at = time.monotonic() - 301

    incident_response_adapter.send_incident_alert("test-service", "emergency_lockdown_active")
    incident_response_adapter.send_incident_alert("test-service", "emergency_lockdown_active")

    assert captured == [{"service": "test-service", "event": "emergency_lockdown_active", "at_unix": captured[0]["at_unix"]}]
