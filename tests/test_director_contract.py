import pytest

from ai_provider_gateway.adapters.redis_adapter import CacheBackendError
from ai_provider_gateway.application import director
from ai_provider_gateway.application.director import (
    CapabilityRequest,
    ProviderCallError,
    request_capability,
)
from ai_provider_gateway.domain.quota import QuotaExceeded, RateLimitExceeded


class MemoryCache:
    def __init__(self, *, read_error=None, write_error=None):
        self.values = {}
        self.read_error = read_error
        self.write_error = write_error

    def get(self, key):
        if self.read_error:
            raise self.read_error
        return self.values.get(key)

    def set(self, key, value, ttl_seconds):
        if self.write_error:
            raise self.write_error
        self.values[key] = value

    def delete(self, key):
        self.values.pop(key, None)


@pytest.fixture(autouse=True)
def isolated_controls(monkeypatch):
    class AllowAll:
        def require(self, provider, *, limit, window_seconds=60):
            return None

    class CountAll:
        def record(self, provider, amount=1, *, limit=None):
            return amount

    monkeypatch.setattr(director, "_rate_limiter", AllowAll())
    monkeypatch.setattr(director, "_quota_monitor", CountAll())


def request(prompt="test"):
    return CapabilityRequest(bot="consumer", capability="summarize", prompt=prompt)


def test_primary_provider_failure_uses_alternate_provider():
    calls = []

    def primary(_):
        calls.append("primary")
        raise ProviderCallError("provider unavailable")

    def alternate(_):
        calls.append("alternate")
        return "alternate result"

    result = request_capability(
        request(), provider_call=primary, alternate_provider_calls=(("backup", alternate),),
        local_fallback=lambda: "local", cache=MemoryCache(),
    )
    assert result == "alternate result"
    assert calls == ["primary", "alternate"]


def test_all_provider_failures_use_consumer_fallback():
    result = request_capability(
        request(),
        provider_call=lambda _: (_ for _ in ()).throw(ProviderCallError("primary down")),
        alternate_provider_calls=(("backup", lambda _: (_ for _ in ()).throw(TimeoutError())),),
        local_fallback=lambda: "local result",
        cache=MemoryCache(),
    )
    assert result == "local result"


def test_unexpected_programming_error_is_not_hidden():
    with pytest.raises(AssertionError, match="bug"):
        request_capability(
            request(),
            provider_call=lambda _: (_ for _ in ()).throw(AssertionError("bug")),
            local_fallback=lambda: "must not run",
            cache=MemoryCache(),
        )


def test_cache_backend_read_failure_does_not_block_provider():
    cache = MemoryCache(read_error=CacheBackendError("redis unavailable"))
    result = request_capability(
        request(), provider_call=lambda _: "provider result",
        local_fallback=lambda: "local", cache=cache,
    )
    assert result == "provider result"


def test_cache_backend_write_failure_does_not_discard_provider_result():
    cache = MemoryCache(write_error=CacheBackendError("redis unavailable"))
    result = request_capability(
        request(), provider_call=lambda _: "provider result",
        local_fallback=lambda: "local", cache=cache,
    )
    assert result == "provider result"


def test_rate_limit_exhaustion_uses_alternate_provider(monkeypatch):
    class Limited:
        def require(self, provider, *, limit, window_seconds=60):
            if provider == "primary":
                raise RateLimitExceeded("limited")

    monkeypatch.setattr(director, "_rate_limiter", Limited())
    result = request_capability(
        request(), provider_call=lambda _: "primary",
        alternate_provider_calls=(("backup", lambda _: "backup"),),
        local_fallback=lambda: "local", cache=MemoryCache(),
    )
    assert result == "backup"


def test_quota_exhaustion_uses_consumer_fallback(monkeypatch):
    class Exhausted:
        def record(self, provider, amount=1, *, limit=None):
            raise QuotaExceeded("exhausted")

    monkeypatch.setattr(director, "_quota_monitor", Exhausted())
    result = request_capability(
        request(), provider_call=lambda _: "provider",
        local_fallback=lambda: "local", cache=MemoryCache(),
    )
    assert result == "local"
