"""Central capability dispatch with caching and safe local fallbacks.

Analogy: a dispatcher at a delivery company. It checks the cache (warehouse
shelf) first; on a miss it tries the primary courier (provider), then backup
couriers (alternates), and finally falls back to a local driver (local_fallback)
so the customer always gets an answer.

Layers touched:
- Boundary: none
- Validation: request fields
- Orchestration: cache -> rate limit -> retry -> fallback
- Core: none
- Persistence: cache store
- External / OS: OpenAI SDK
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import logging
from typing import Callable, TypeVar

from ..adapters.settings_adapter import get_gateway_settings

from ..adapters.cache_adapter import CacheAdapter, create_cache_adapter
from ..adapters.retry_adapter import retry_transient
from ..domain.quota import QuotaMonitor, SlidingWindowRateLimiter

T = TypeVar("T")


@dataclass(frozen=True)
class CapabilityRequest:
    """One optional AI request made by a specialized marketing bot."""

    bot: str
    capability: str
    prompt: str
    model: str | None = None
    provider: str = "primary"
    cache_ttl_seconds: int = 900
    rate_limit: int = 30


_logger = logging.getLogger(__name__)
_rate_limiter = SlidingWindowRateLimiter()
_quota_monitor = QuotaMonitor()


# =============================================================================
# LIVE VERTICAL SLICES — ordered by PROJECT_STRUCTURE.md priority
# Shared request/cache/rate-limit helpers are initialized above. The first two
# slices enter request_capability: dispatch/fallback, then cache and limits.
# =============================================================================
# SHARED CONTRACT — provider-backed products request optional capabilities here.
# STANDALONE — copy only this generic orchestration when the app cannot depend on the shared gateway.
def request_capability(
    request: CapabilityRequest,
    *,
    provider_call: Callable[[CapabilityRequest], T],
    local_fallback: Callable[[], T],
    cache: CacheAdapter | None = None,
    attempts: int = 3,
    alternate_provider_calls: tuple[tuple[str, Callable[[CapabilityRequest], T]], ...] = (),
) -> T:
    """Request optional AI through the shared layer.

    Cached responses avoid repeated quota use. Provider calls are rate limited,
    counted, retried only for transient transport errors, and fall back to the
    bot's own deterministic capability on provider failure.
    """
    if not request.bot.strip() or not request.capability.strip() or not request.prompt.strip():
        raise ValueError("bot, capability and prompt are required")
    if request.cache_ttl_seconds < 1 or request.rate_limit < 1:
        raise ValueError("cache TTL and rate limit must be positive")

    store = cache or create_cache_adapter()
    digest = sha256(request.prompt.encode("utf-8")).hexdigest()
    cache_key = f"ai-capability:{request.bot}:{request.capability}:{request.provider}:{request.model or 'default'}:{digest}"
    try:
        cached = store.get(cache_key)
    # GENERAL RECOVERY BOUNDARY: cache failure must not block a useful provider request.
    except Exception:
        cached = None
    if cached is not None:
        return cached

    candidates = ((request.provider, provider_call), *alternate_provider_calls)
    for provider, call in candidates:
        try:
            _rate_limiter.require(provider, limit=request.rate_limit)

            def counted_call() -> T:
                _quota_monitor.record(provider)
                return call(request)

            result = retry_transient(counted_call, attempts=attempts)
            try:
                store.set(cache_key, result, request.cache_ttl_seconds)
            # GENERAL RECOVERY BOUNDARY: cache outage must not discard a successful result.
            except Exception:
                # A cache outage must not discard a successful provider result.
                pass
            return result
        # GENERAL RECOVERY BOUNDARY: try another provider or the local fallback after provider failure.
        except Exception as error:
            _logger.warning(
                "provider_capability_failed",
                extra={"bot": request.bot, "capability": request.capability, "provider": provider, "error_type": type(error).__name__},
            )
            continue
    return local_fallback()


# SHARED CONTRACT — standard OpenAI-compatible text capability with a caller-owned fallback.
# STANDALONE — copy only when an independent app needs this provider path.
def request_ai_capability(
    request: CapabilityRequest,
    *,
    local_fallback: Callable[[], str],
    cache: CacheAdapter | None = None,
) -> str:
    """Use the configured shared text model when available, otherwise fallback."""
    from ...ai_adapter import provider_api_key, provider_base_url, provider_name

    mode = provider_name()
    if mode not in {"openai", "openai_compatible", "auto"} or not provider_api_key():
        return local_fallback()

    def call(configured_request: CapabilityRequest) -> str:
        from openai import OpenAI

        settings = get_gateway_settings()
        model = configured_request.model or settings.ai_model
        if not model:
            raise RuntimeError("PROJECT_AI_MODEL is required for AI generation")
        client = OpenAI(api_key=provider_api_key(), base_url=provider_base_url())
        response = client.responses.create(model=model, input=configured_request.prompt)
        output = response.output_text.strip()
        if not output:
            raise ValueError("AI provider returned an empty response")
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
        )
    return request_capability(
        configured_request,
        provider_call=call,
        local_fallback=local_fallback,
        cache=cache,
    )


# SHARED CONTRACT — process-local usage reporting for gateway callers.
# STANDALONE — copy only with the matching local quota monitor.
def quota_used(provider: str = "primary") -> int:
    """Return this process's observed provider request count."""
    return _quota_monitor.used(provider)
