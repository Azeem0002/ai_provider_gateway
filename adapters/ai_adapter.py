"""Provider configuration and generic OpenAI-compatible adapter operations."""

from __future__ import annotations

import json
from typing import Any

from .settings_adapter import get_gateway_settings


def get_provider_name() -> str:
    """Return the configured provider mode, retaining the legacy setting fallback."""
    settings = get_gateway_settings()
    return (settings.ai_provider or settings.legacy_ai_provider or "deterministic").strip().lower()


# SECURITY TYPE: secret handling. Read provider credentials only at the adapter
# boundary; do not place the returned value in logs, result DTOs, or cache keys.
def get_provider_api_key() -> str:
    """Read the shared provider key, with the conventional OpenAI fallback."""
    settings = get_gateway_settings()
    return (settings.ai_api_key or settings.openai_api_key).strip()


def get_provider_base_url() -> str | None:
    """Return an optional OpenAI-compatible endpoint URL without a trailing slash."""
    value = get_gateway_settings().ai_base_url.strip().rstrip("/")
    return value or None


def is_provider_ready() -> bool:
    """Return whether a non-deterministic provider has credentials configured."""
    return bool(get_provider_api_key()) and get_provider_name() != "deterministic"


def select_ai_provider() -> str:
    """Return the configured provider mode."""
    return get_provider_name()


def build_provider_payload(prompt: str, *, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build a normalized provider request shell."""
    return {
        "provider": select_ai_provider(),
        "prompt": prompt.strip(),
        "metadata": metadata or {},
        "provider_ready": is_provider_ready(),
    }


# SECURITY TYPE: outbound data boundary and response allow-listing. Callers must
# authorize the operation and minimize sensitive text before sending it here.
def classify_allowed_text(
    *, text: str, labels: tuple[str, ...], instruction: str, model: str
) -> str | None:
    """Classify text into a caller-supplied allow-listed label.

    Provider/API failures return None so the consuming capability can apply
    its own deterministic fallback. Configuration/programming errors are not
    silently converted into provider results.
    """
    if get_provider_name() not in {"openai", "openai_compatible", "auto"}:
        return None
    api_key = get_provider_api_key()
    if not api_key or not text.strip() or not labels or not model.strip():
        return None

    try:
        from openai import OpenAI, OpenAIError
    except ImportError as error:
        raise RuntimeError("Install the openai extra to use classify_allowed_text") from error

    try:
        client = OpenAI(api_key=api_key, base_url=get_provider_base_url())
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
    except OpenAIError:
        return None

    try:
        payload = json.loads(response.output_text)
    except (TypeError, json.JSONDecodeError):
        return None
    label = payload.get("label") if isinstance(payload, dict) else None
    return label if isinstance(label, str) and label in labels else None
