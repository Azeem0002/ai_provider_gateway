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
    nested: dict = {"profile": {"authorization": "Bearer secret", "safe": "visible"}}
    nested["self"] = nested
    redacted = redact_secrets(nested)
    assert redacted["profile"]["authorization"] == "[REDACTED]"
    assert redacted["profile"]["safe"] == "visible"
    assert redacted["self"] == "[REDACTED: recursive value]"
    assert require_request_id("request-1") == "request-1"

    limiter = SlidingWindowRateLimiter(limit=1, window_seconds=60)
    assert limiter.allow("user-1")
    assert not limiter.allow("user-1")
    with observe_operation(logging.getLogger("test"), "test.operation"):
        assert get_correlation_id()


def test_rate_limiter_uses_one_shared_redis_counter_when_configured() -> None:
    """The production path uses an atomic Redis increment-with-expiry script."""
    class FakeRedis:
        def __init__(self) -> None:
            self.counts: dict[str, int] = {}
            self.expirations: dict[str, int] = {}
            self.scripts: list[str] = []

        def eval(self, script: str, key_count: int, key: str, seconds: int) -> int:
            assert key_count == 1
            self.scripts.append(script)
            self.counts[key] = self.counts.get(key, 0) + 1
            if self.counts[key] == 1:
                self.expirations[key] = seconds
            return self.counts[key]

    limiter = SlidingWindowRateLimiter(limit=1, window_seconds=60, policy_name="test:shared")
    fake_redis = FakeRedis()
    limiter._redis_client = fake_redis

    assert limiter.allow("user-1")
    assert not limiter.allow("user-1")
    assert fake_redis.expirations
    assert len(fake_redis.scripts) == 2
    assert "redis.call('INCR'" in fake_redis.scripts[0]
    assert "redis.call('EXPIRE'" in fake_redis.scripts[0]


def test_rate_limiter_bounds_local_identity_tracking(monkeypatch) -> None:
    from ai_provider_gateway.adapters import security_adapter

    monkeypatch.delenv("PROJECT_REDIS_URL", raising=False)
    monkeypatch.setattr(security_adapter, "_MAX_LOCAL_RATE_LIMIT_IDENTITIES", 1)
    limiter = SlidingWindowRateLimiter(limit=10, window_seconds=60)

    assert limiter.allow("client-one")
    assert not limiter.allow("client-two")
    assert len(limiter._attempts) == 1


@pytest.mark.parametrize("value", ["", "bad\nrequest", "white space", "x" * 129])
def test_request_id_rejects_empty_oversized_or_log_unsafe_values(value: str) -> None:
    with pytest.raises(ValueError):
        require_request_id(value)


def test_redis_rate_limit_policies_do_not_share_counters() -> None:
    class FakeRedis:
        def __init__(self) -> None:
            self.counts: dict[str, int] = {}

        def eval(self, script: str, key_count: int, key: str, seconds: int) -> int:
            del script, key_count, seconds
            self.counts[key] = self.counts.get(key, 0) + 1
            return self.counts[key]

    redis = FakeRedis()
    general = SlidingWindowRateLimiter(limit=2, window_seconds=60, policy_name="service:general")
    auth = SlidingWindowRateLimiter(limit=1, window_seconds=60, policy_name="service:auth")
    second_worker = SlidingWindowRateLimiter(limit=2, window_seconds=60, policy_name="service:general")
    general._redis_client = auth._redis_client = second_worker._redis_client = redis

    assert general.allow("192.0.2.1")
    assert auth.allow("192.0.2.1")
    assert second_worker.allow("192.0.2.1")
    assert not general.allow("192.0.2.1")
    assert not second_worker.allow("192.0.2.1")
    assert not auth.allow("192.0.2.1")
    assert len(redis.counts) == 2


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
