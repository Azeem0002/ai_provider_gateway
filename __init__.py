"""AI provider gateway and reusable reliability adapters for project_rm products.

AI/provider exports are loaded on first access so consumers of unrelated
submodules, such as the shared HTTP security primitives, do not load Adbot.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

__all__ = [
    "generate_campaign_creatives",
    "classify_allowed_text",
    "provider_api_key",
    "provider_base_url",
    "provider_name",
    "is_provider_ready",
    "select_ai_provider",
]


def __getattr__(name: str) -> Any:
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = import_module(".adapters.ai_adapter", __name__)
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
