"""Validated settings for shared provider and production backend adapters.

Analogy: a checklist handed to every new employee (module) on their first
day. Pydantic Settings reads environment variables, validates types, and
supplies defaults, so no module has to guess whether PROJECT_AI_API_KEY is
set or empty.

Layers touched:
- Boundary: environment variables
- Validation: Pydantic Settings
- Orchestration: none
- Core: none
- Persistence: none
- External / OS: env
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class GatewaySettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False)

    ai_provider: str = Field(default="", validation_alias="PROJECT_AI_PROVIDER")
    legacy_ai_provider: str = Field(default="", validation_alias="PROJECT_18_AI_PROVIDER")
    ai_api_key: str = Field(default="", validation_alias="PROJECT_AI_API_KEY")
    openai_api_key: str = Field(default="", validation_alias="OPENAI_API_KEY")
    ai_base_url: str = Field(default="", validation_alias="PROJECT_AI_BASE_URL")
    ai_model: str = Field(default="", validation_alias="PROJECT_AI_MODEL")
    redis_url: str = Field(default="", validation_alias="PROJECT_REDIS_URL")
    celery_broker_url: str = Field(default="", validation_alias="PROJECT_CELERY_BROKER_URL")
    emergency_lockdown: str = Field(default="", validation_alias="PROJECT_EMERGENCY_LOCKDOWN")
    incident_alert_webhook: str = Field(default="", validation_alias="PROJECT_INCIDENT_ALERT_WEBHOOK")


def get_gateway_settings() -> GatewaySettings:
    """Load the current deployment settings."""
    return GatewaySettings()
