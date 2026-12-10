"""Capability dispatch with explicit provider, cache and quota failure boundaries."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import logging
from typing import Callable, TypeVar

from ..adapters.settings_adapter import get_gateway_settings
from ..adapters.cache_adapter import CacheAdapter, create_cache_adapter
from ..adapters.retry_adapter import retry_transient
from ..domain.quota import QuotaExceeded, QuotaMonitor, RateLimitExceeded, SlidingWindowRateLimiter
from ..domain.validation import validate_capability_request

T = TypeVar("T")


class ProviderCallError(RuntimeError):
    """A known provider-side failure that may trigger alternate-provider fallback."""


class ProviderConfigurationError(RuntimeError):
    """A missing or invalid provider configuration; do not hide it as provider failure."""


@dataclass(frozen=True)
class CapabilityRequest:
    """One optional AI request made by a consuming capability."""

    bot: str
    capability: str
    prompt: str
    model: str | None = None
    provider: str = "primary"
    cache_ttl_seconds: int = 900
    rate_limit: int = 30
    quota_limit: int | None = None


_logger = logging.getLogger(__name__)


def _create_reliability_controls():
    """Use shared Redis controls when configured, local controls otherwise."""
    if get_gateway_settings().redis_url.strip():
        from ..adapters.redis_adapter import RedisQuotaMonitor, RedisRateLimiter
        return RedisRateLimiter(), RedisQuotaMonitor()
    return SlidingWindowRateLimiter(), QuotaMonitor()


_rate_limiter, _quota_monitor = _create_reliability_controls()


# SECURITY TYPE: quota/rate enforcement. This controls provider spend and
# request volume; consumer authorization and capability permissions stay upstream.
def request_capability(
    request: CapabilityRequest,
    *,
    provider_call: Callable[[CapabilityRequest], T],
    local_fallback: Callable[[], T],
    cache: CacheAdapter | None = None,
    attempts: int = 3,
    alternate_provider_calls: tuple[tuple[str, Callable[[CapabilityRequest], T]], ...] = (),
) -> T:
    """Dispatch to primary/alternate providers, then the consumer's local fallback.

    Unexpected programming/configuration errors intentionally propagate. Only
    known provider, transport, quota and cache-backend failures are recovered.
    """
    validate_capability_request(
        bot=request.bot,
        capability=request.capability,
        prompt=request.prompt,
        cache_ttl_seconds=request.cache_ttl_seconds,
        rate_limit=request.rate_limit,
        quota_limit=request.quota_limit,
    )

    store = cache or create_cache_adapter()
    digest = sha256(request.prompt.encode("utf-8")).hexdigest()
    cache_key = (
        f"ai-capability:{request.bot}:{request.capability}:{request.provider}:"
        f"{request.model or 'default'}:{digest}"
    )
    from ..adapters.redis_adapter import CacheBackendError
    try:
        cached = store.get(cache_key)
    except (CacheBackendError, TimeoutError, OSError, ConnectionError) as error:
        _logger.warning("ai_cache_read_failed", extra={"error_type": type(error).__name__})
        cached = None
    if cached is not None:
        return cached

    candidates = ((request.provider, provider_call), *alternate_provider_calls)
    recoverable = (
        ProviderCallError, TimeoutError, OSError, ConnectionError,
        RateLimitExceeded, QuotaExceeded,
    )
    for provider, call in candidates:
        try:
            _rate_limiter.require(provider, limit=request.rate_limit)

            def counted_call() -> T:
                _quota_monitor.record(provider, limit=request.quota_limit)
                return call(request)

            result = retry_transient(counted_call, attempts=attempts)
            try:
                store.set(cache_key, result, request.cache_ttl_seconds)
            except (CacheBackendError, TimeoutError, OSError, ConnectionError) as error:
                _logger.warning("ai_cache_write_failed", extra={"error_type": type(error).__name__})
            return result
        except recoverable as error:
            _logger.warning(
                "provider_capability_failed",
                extra={
                    "bot": request.bot,
                    "capability": request.capability,
                    "provider": provider,
                    "error_type": type(error).__name__,
                },
            )
    return local_fallback()


def request_ai_capability(
    request: CapabilityRequest,
    *,
    local_fallback: Callable[[], str],
    cache: CacheAdapter | None = None,
) -> str:
    """Call the configured OpenAI-compatible provider or the consumer fallback."""
    from ..adapters.ai_adapter import get_provider_api_key, get_provider_base_url, get_provider_name

    mode = get_provider_name()
    if mode not in {"openai", "openai_compatible", "auto"} or not get_provider_api_key():
        return local_fallback()

    def call(configured_request: CapabilityRequest) -> str:
        try:
            from openai import OpenAI, OpenAIError
        except ImportError as error:
            raise ProviderConfigurationError(
                "Install the openai extra to use the configured provider"
            ) from error

        settings = get_gateway_settings()
        model = configured_request.model or settings.ai_model
        if not model:
            raise ProviderConfigurationError("PROJECT_AI_MODEL is required for AI generation")
        try:
            client = OpenAI(api_key=get_provider_api_key(), base_url=get_provider_base_url())
            response = client.responses.create(model=model, input=configured_request.prompt)
        except OpenAIError as error:
            raise ProviderCallError("AI provider request failed") from error
        output = response.output_text.strip()
        if not output:
            raise ProviderCallError("AI provider returned an empty response")
        return output

    configured_request = request
    if request.provider == "primary":
        configured_request = CapabilityRequest(
            bot=request.bot,
            capability=request.capability,
            prompt=request.prompt,
            model=request.model,
            provider=mode,
            cache_ttl_seconds=request.cache_ttl_seconds,
            rate_limit=request.rate_limit,
            quota_limit=request.quota_limit,
        )
    return request_capability(
        configured_request, provider_call=call, local_fallback=local_fallback, cache=cache
    )


def get_quota_used(provider: str = "primary") -> int:
    """Return the configured backend's observed provider request count."""
    return _quota_monitor.used(provider)
