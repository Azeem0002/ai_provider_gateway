"""Stable integration contract for applications consuming the AI gateway."""

PROJECT_NAME = "ai_provider_gateway"


def _get_frontend_contract() -> dict:
    return {
        "project": PROJECT_NAME,
        "use_cases": [
            {
                "name": "request_optional_provider_capability",
                "purpose": "Request a provider-backed result or deterministic consumer fallback.",
            },
            {
                "name": "reuse_cached_result_and_enforce_limits",
                "purpose": "Avoid repeated provider work and enforce shared usage controls.",
            },
            {
                "name": "claim_and_complete_idempotent_operation",
                "purpose": "Atomically reserve an operation key and persist its completed result.",
            },
            {
                "name": "publish_background_work_and_operate_controls",
                "purpose": "Publish optional background work and use shared operational safeguards.",
            },
        ],
        "contract_kind": "provider-integration",
        "frontend_rule": (
            "Call this gateway for provider connectivity and shared reliability. "
            "Keep prompts, domain policy, authorization, and business outcomes in the consumer."
        ),
        "primary_boundary": (
            "Provider connectivity and reliability adapters; task planning, bot selection, "
            "multi-step orchestration, and product-specific policy are outside this gateway."
        ),
        "environment": [
            "PROJECT_AI_PROVIDER (openai | openai_compatible | deterministic)",
            "PROJECT_AI_API_KEY",
            "PROJECT_AI_BASE_URL (optional, for a Responses-compatible endpoint)",
            "PROJECT_AI_MODEL",
            "PROJECT_REDIS_URL (optional shared cache, idempotency, rate and quota state)",
        ],
        "public_operations": [
            "get_provider_name",
            "is_provider_ready",
            "select_ai_provider",
            "get_provider_api_key",
            "get_provider_base_url",
            "build_provider_payload",
            "classify_allowed_text",
            "application.director.request_ai_capability",
            "application.director.request_capability",
            "domain.quota.SlidingWindowRateLimiter",
            "domain.quota.QuotaMonitor",
            "idempotency_adapter.create_idempotency_store",
            "idempotency_adapter.InMemoryIdempotencyStore.claim/complete/release",
            "queue_adapter.publish_domain_event",
            "celery_adapter.publish_task",
            "observability_adapter",
            "security_adapter",
            "incident_response_adapter",
            "redis_adapter.RedisCache",
            "redis_adapter.RedisIdempotencyStore",
            "redis_adapter.RedisRateLimiter",
            "redis_adapter.RedisQuotaMonitor",
            "retry_adapter.retry_transient",
        ],
        "integration_notes": (
            "The consumer owns its worker registration and lifecycle. The gateway publishes "
            "task names but does not register product task handlers."
        ),
        "consumer_examples": ["adbot_9", "auto_trading_bot_14", "seo_tool_16"],
        "frontend_must_send": ["prompt text", "optional metadata"],
        "frontend_should_handle": [
            "provider not configured",
            "deterministic fallback mode",
            "quota/rate limit exhaustion",
            "provider failure",
        ],
    }


def get_frontend_contract() -> dict:
    """Return the stable provider/integration handoff contract."""
    return _get_frontend_contract()


def request_ai_capability(*, bot: str, capability: str, prompt: str, local_fallback, model: str | None = None):
    """Request an optional AI capability through shared provider reliability."""
    from ..application.director import CapabilityRequest, request_ai_capability as dispatch

    return dispatch(
        CapabilityRequest(bot=bot, capability=capability, prompt=prompt, model=model),
        local_fallback=local_fallback,
    )
