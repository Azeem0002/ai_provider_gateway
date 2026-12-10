"""AI provider gateway and reusable reliability adapters."""

from __future__ import annotations

from importlib import import_module
from typing import Any

__all__ = [
    "classify_allowed_text",
    "provider_api_key",
    "provider_base_url",
    "provider_name",
    "is_provider_ready",
    "select_ai_provider",
    "build_provider_payload",
    "CapabilityRequest",
    "ProviderCallError",
    "ProviderConfigurationError",
    "request_capability",
    "request_ai_capability",
    "quota_used",
]


def __getattr__(name: str) -> Any:
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    if name in {"CapabilityRequest", "ProviderCallError", "ProviderConfigurationError", "request_capability", "request_ai_capability", "quota_used"}:
        module = import_module(".application.director", __name__)
    else:
        module = import_module(".adapters.ai_adapter", __name__)
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
