from ai_provider_gateway.adapters.celery_adapter import get_celery_broker_url
from ai_provider_gateway.adapters.redis_adapter import get_redis_url


def test_production_backend_defaults_are_configurable(monkeypatch) -> None:
    monkeypatch.setenv("PROJECT_REDIS_URL", "redis://example:6379/2")
    monkeypatch.delenv("PROJECT_CELERY_BROKER_URL", raising=False)
    assert get_redis_url() == "redis://example:6379/2"
    assert get_celery_broker_url() == "redis://example:6379/2"
