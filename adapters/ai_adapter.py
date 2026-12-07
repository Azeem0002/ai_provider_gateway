"""Shared AI/provider adapter for project_rm.

This monolith centralizes provider selection and marketing-copy generation so
projects stop inventing separate AI wrappers for the same job.

Analogy: a shared kitchen in an office building. Instead of every team buying
its own oven (provider wrapper), they all use one kitchen with one recipe card
(settings_adapter). The kitchen does not decide what dish a team wants; it only
provides the oven, ingredients, and a clean counter.

Read outcomes in the ranked order in PROJECT_STRUCTURE.md: generic capability dispatch and cache/limit handling in core orchestration, completed-result reuse in the idempotency adapters, then optional queue/operations. The AdBot-specific campaign creative slice is kept last in this module.

Layers touched:
- Boundary: none (no HTTP/CLI here)
- Validation: prompt.strip(), labels non-empty checks
- Orchestration: retry/fallback lives in core/orchestration/director.py
- Core: campaign copy shaping (product policy)
- Persistence: none
- External / OS: OpenAI SDK call in classify_allowed_text
"""

from __future__ import annotations

import json
from typing import Any
from .settings_adapter import get_gateway_settings

from adbot_9.models import AdCreative, AdPlatform, CampaignGoal, CampaignRequest, CityDemandSignal



# ============================================
# Private helpers - Implementation details
# Read after entering through a public function below.
# ============================================
# SINGLE-PRODUCT POLICY PRIVATE HELPER — omit from unrelated standalone apps;
# this CTA vocabulary belongs only to Adbot campaign copy.
def _platform_cta(platform: AdPlatform, goal: CampaignGoal) -> str:
    if platform == AdPlatform.WHATSAPP:
        return "Message on WhatsApp"
    if goal == CampaignGoal.LEADS:
        return "Get quote"
    if goal == CampaignGoal.SALES:
        return "Shop now"
    if goal == CampaignGoal.RETARGETING:
        return "See offer"
    return "Learn more"


# SINGLE-PRODUCT POLICY PRIVATE HELPER — omit unless the local product owns these ad platforms.
def _platform_headline_limit(platform: AdPlatform) -> int:
    return 30 if platform == AdPlatform.GOOGLE else 48


# OPTIONAL IN STANDALONE PRIVATE HELPER — copy only with a provider character-limit requirement.
def _trim(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


# SINGLE-PRODUCT POLICY PRIVATE HELPER — omit; CityDemandSignal is Adbot vocabulary.
def _location_text(signal: CityDemandSignal) -> str:
    return signal.city or signal.region


# SINGLE-PRODUCT POLICY PRIVATE HELPER — omit; CampaignGoal is Adbot policy.
def _angle_for_goal(goal: CampaignGoal) -> str:
    if goal == CampaignGoal.LEADS:
        return "fast local help"
    if goal == CampaignGoal.SALES:
        return "available now with clear pricing"
    if goal == CampaignGoal.RETARGETING:
        return "the option worth coming back to"
    return "a practical option people are already searching for"


# SINGLE-PRODUCT POLICY PRIVATE HELPER — omit from unrelated standalone apps.
def _build_headline(request: CampaignRequest, signal: CityDemandSignal) -> str:
    text = f"{request.product} in {_location_text(signal)}"
    return _trim(text, _platform_headline_limit(request.platform))


# SINGLE-PRODUCT POLICY PRIVATE HELPER — omit from unrelated standalone apps.
def _build_primary_text(request: CampaignRequest, signal: CityDemandSignal) -> str:
    return (
        f"People around {_location_text(signal)} are showing demand for {request.product}. "
        f"Position your offer as {_angle_for_goal(request.goal)} for {request.audience}. "
        "Use a clear landing page, proof, price/benefit, and one direct next step."
    )


# SINGLE-PRODUCT POLICY PRIVATE HELPER — omit from unrelated standalone apps.
def _build_landing_page_hint(request: CampaignRequest, signal: CityDemandSignal) -> str:
    return (
        f"Landing page should mention {_location_text(signal)}, show the {request.product} offer, "
        "include proof, answer price/delivery questions, and collect one simple action."
    )


# SINGLE-PRODUCT POLICY PRIVATE HELPER — omit; it assembles Adbot's local model.
def _build_creative(request: CampaignRequest, signal: CityDemandSignal) -> AdCreative:
    return AdCreative(
        platform=request.platform,
        city=signal.city,
        headline=_build_headline(request, signal),
        primary_text=_build_primary_text(request, signal),
        call_to_action=_platform_cta(request.platform, request.goal),
        landing_page_hint=_build_landing_page_hint(request, signal),
    )




# =============================================================================
# LIVE VERTICAL SLICES — ordered by PROJECT_STRUCTURE.md priority
# Shared provider configuration/payload operations support capability dispatch.
# The AdBot-specific creative outcome is the final slice and appears last below.
# =============================================================================
# OPTIONAL IN STANDALONE — copy only if this product actually generates ad creatives.
def provider_name() -> str:
    """Return the shared provider mode, retaining the legacy setting as fallback."""
    settings = get_gateway_settings()
    return (settings.ai_provider or settings.legacy_ai_provider or "deterministic").strip().lower()


# OPTIONAL IN STANDALONE — copy only with this provider integration; keep API keys at the adapter edge.
def provider_api_key() -> str:
    """Read one shared key, with OpenAI's conventional variable as fallback.

    Consumers configure the generic ``PROJECT_AI_*`` contract once.  The
    fallback keeps existing OpenAI deployments working while projects migrate.
    """
    settings = get_gateway_settings()
    return (settings.ai_api_key or settings.openai_api_key).strip()


# OPTIONAL IN STANDALONE — copy only when the selected provider supports a configurable endpoint.
def provider_base_url() -> str | None:
    """Return an optional OpenAI-compatible endpoint URL without a trailing slash."""
    value = get_gateway_settings().ai_base_url.strip().rstrip("/")
    return value or None


# OPTIONAL IN STANDALONE — copy only with the AI provider capability.
def is_provider_ready() -> bool:
    """Return whether a paid AI provider is configured."""
    return bool(provider_api_key()) and provider_name() != "deterministic"


# OPTIONAL IN STANDALONE — copy only if the app deliberately supports provider selection.
def select_ai_provider() -> str:
    """Return the provider the app should use right now."""
    return provider_name()


# OPTIONAL IN STANDALONE — copy only if its chosen AI provider needs this payload shape.
def build_provider_payload(prompt: str, *, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build a reusable provider request shell for later OpenAI/third-party calls."""
    return {
        "provider": select_ai_provider(),
        "prompt": prompt.strip(),
        "metadata": metadata or {},
        "provider_ready": is_provider_ready(),
    }


# OPTIONAL IN STANDALONE — copy only for an AI classification feature with an explicit safe-label policy.
def classify_allowed_text(*, text: str, labels: tuple[str, ...], instruction: str, model: str) -> str | None:
    """Classify text into an allow-listed label through the configured provider.

    This is the shared provider boundary for projects that need a small,
    structured classification.  It returns ``None`` for an unconfigured or
    failed provider so each product can retain its own safe fallback policy.
    """
    if provider_name() not in {"openai", "openai_compatible", "auto"}:
        return None
    api_key = provider_api_key()
    if not api_key or not text.strip() or not labels:
        return None
    try:
        from openai import OpenAI

        # The official SDK accepts a custom base URL.  This gives every project
        # one configuration shape for OpenAI and providers that implement its
        # Responses-compatible API; it does not pretend unrelated API keys or
        # protocols are interchangeable.
        client = OpenAI(api_key=api_key, base_url=provider_base_url())
        response = client.responses.create(
            model=model,
            input=(
                f"{instruction}\n\nAllowed labels: {', '.join(labels)}.\n"
                f"Return the best label for this input: {text.strip()}"
            ),
            text={
                "format": {
                    "type": "json_schema",
                    "name": "allowed_label",
                    "strict": True,
                    "schema": {
                        "type": "object",
                        "properties": {"label": {"type": "string", "enum": list(labels)}},
                        "required": ["label"],
                        "additionalProperties": False,
                    },
                }
            },
        )
        payload = json.loads(response.output_text)
        label = payload.get("label") if isinstance(payload, dict) else None
        return label if isinstance(label, str) and label in labels else None
    except Exception:
        # Provider details are intentionally not allowed to break a local job.
        return None


# SINGLE-PRODUCT POLICY — do not copy these campaign-creative helpers into a
# standalone app. A product that adopts AI defines its own request, prompt,
# allowed labels, and result model; copying Adbot policy would be a bug.


# SINGLE-PRODUCT POLICY — omit from unrelated standalone apps; it is Adbot campaign-generation logic, not generic gateway infrastructure.
def generate_campaign_creatives(request: CampaignRequest, signals: list[CityDemandSignal]) -> list[AdCreative]:
    """Generate platform-ready ad drafts from the strongest demand signals."""
    seen_locations: set[str] = set()
    creatives: list[AdCreative] = []
    for signal in signals:
        location_key = signal.city or signal.region
        if location_key in seen_locations:
            continue
        seen_locations.add(location_key)
        creatives.append(_build_creative(request, signal))
        if len(creatives) >= request.max_locations:
            break
    return creatives
