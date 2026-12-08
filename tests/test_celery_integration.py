"""Broker/worker contract test against the configured Redis broker."""

import os
from uuid import uuid4

import pytest

pytest.importorskip("celery")
pytest.importorskip("redis")

from celery.contrib.testing.worker import start_worker

from ai_provider_gateway.adapters.celery_adapter import create_celery_app, publish_task


def test_registered_consumer_task_runs_through_redis_broker():
    if not os.getenv("PROJECT_REDIS_URL"):
        pytest.skip("PROJECT_REDIS_URL is not configured")

    app = create_celery_app(f"gateway-integration-{uuid4().hex}")
    task_name = f"tests.echo.{uuid4().hex}"

    @app.task(name=task_name)
    def echo(payload):
        return payload

    with start_worker(app, pool="prefork", concurrency=1, perform_ping_check=False):
        result = publish_task(app, task_name, {"value": "worker-result"})
        assert result.get(timeout=15) == {"value": "worker-result"}
