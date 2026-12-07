"""Integration contract adapter for ai_provider_gateway.

This module is the "front door" for every other app that wants to use the
shared AI provider. It does NOT call a live provider itself. Instead it
documents the stable surface (use cases, environment variables, public
operations) so consuming projects can depend on it without re-deriving the
contract.

Analogy: think of this file as the reception desk of a shared office building.
The desk does not do your actual work; it hands you the building's directory,
rules, and a badge so you can reach the right department on your own.

Public shared-contract flow:
consuming application -> provider selection/policy -> provider/cache/queue adapters
-> typed provider result.

Layers this module touches:
- Boundary: none (no HTTP/CLI here)
- Validation: none
- Orchestration: none
- Core: none
- Persistence: none
- External / OS: none (pure data + a thin dispatch wrapper)
"""

PROJECT_NAME = "ai_provider_gateway"


# ============================================
# Interface adapter - reusable integration contract
# ============================================
# Integration handoff mental model:
# 1. Projects should call this shared gateway instead of cloning provider logic.
# 2. Provider readiness, selection, and shared prompt shaping belong here.
# 3. Project-specific product rules stay in the consuming app.
# 4. Keep the contract explicit and small enough to remember.



# ============================================
# Private helpers - Implementation details
# Read after entering through a public function below.
# ============================================
# REUSABLE IN STANDALONE PRIVATE HELPER — copy only when a standalone app needs
# a frontend contract document; remove capabilities the local product lacks.
def _get_frontend_contract() -> dict:
    """Return the provider contract a caller can consume."""
    return {
        "project": PROJECT_NAME,
        "use_cases": [
            {"name": "request_optional_provider_capability", "purpose": "Request a provider-backed result or deterministic local fallback."},
            {"name": "reuse_cached_result_and_enforce_limits", "purpose": "Avoid repeated provider work and enforce configured usage controls."},
            {"name": "reuse_completed_idempotency_result", "purpose": "Preserve the first completed result for a scoped operation key."},
            {"name": "publish_background_work_and_operate_controls", "purpose": "Publish optional background work and use shared operational safeguards."},
            {"name": "generate_adbot_campaign_creatives", "purpose": "Generate platform-limited AdBot campaign drafts from demand signals."},
        ],
        "contract_kind": "provider-integration",
        "frontend_rule": "Call this gateway for shared provider selection and AI payload shaping. Do not duplicate provider readiness checks or prompt assembly in consuming projects.",
        "primary_boundary": "AI provider gateway with reusable reliability helpers; arbitrary non-AI provider integrations are outside the current scope.",
        "environment": [
            "PROJECT_AI_PROVIDER (openai | openai_compatible | deterministic)",
            "PROJECT_AI_API_KEY",
            "PROJECT_AI_BASE_URL (optional, for a Responses-compatible endpoint)",
            "PROJECT_AI_MODEL",
        ],
        "public_operations": [
            "provider_name",
            "is_provider_ready",
            "select_ai_provider",
            "provider_api_key",
            "provider_base_url",
            "build_provider_payload",
            "classify_allowed_text",
            "core.orchestration.director.request_ai_capability",
            "core.orchestration.director.request_capability",
            "cache_adapter.create_cache_adapter",
            "core.ai.quota.SlidingWindowRateLimiter",
            "core.ai.quota.QuotaMonitor",
            "idempotency_adapter.create_idempotency_store",
            "queue_adapter.publish_domain_event",
            "celery_adapter.publish_task",
            "observability_adapter",
            "security_adapter",
            "incident_response_adapter",
            "ai_adapter.generate_campaign_creatives",
            "redis_adapter.RedisCache",
            "redis_adapter.RedisIdempotencyStore",
            "retry_adapter.retry_transient",
        ],
        "integration_notes": "This monolith centralizes AI provider behavior; its reliability helpers are independently reusable across project_rm.",
        "consumer_examples": [
            "adbot_9",
            "auto_trading_bot_14",
            "seo_tool_16",
        ],
        "frontend_must_send": [
            "prompt text",
            "optional metadata",
            "project context when the caller needs project-specific shaping",
        ],
        "frontend_should_handle": [
            "provider not configured",
            "deterministic fallback mode",
            "empty or untrimmed prompts",
        ],
    }



# =============================================================================
# LIVE VERTICAL SLICES — ordered by PROJECT_STRUCTURE.md priority
# 1 request_ai_capability -> 2 director cache/limits -> 3 idempotency store
# -> 4 queue/operations -> 5 ai_adapter.generate_campaign_creatives.
# =============================================================================
def get_frontend_contract() -> dict:
    """Public wrapper for the provider/integration handoff contract."""
    return _get_frontend_contract()


def request_ai_capability(*, bot: str, capability: str, prompt: str, local_fallback, model: str | None = None):
    """Request an optional AI capability through shared policy and reliability."""
    from ..application.director import CapabilityRequest, request_ai_capability as dispatch

    return dispatch(
        CapabilityRequest(bot=bot, capability=capability, prompt=prompt, model=model),
        local_fallback=local_fallback,
    )
