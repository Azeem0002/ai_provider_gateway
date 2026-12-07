"""Production Celery binding for shared background jobs.

Analogy: a courier service for jobs that must survive a reboot. The local
queue_adapter is the in-memory tray; Celery is the courier that carries jobs
to a separate worker process and retries them if the worker crashes.

Layers touched:
- Boundary: worker process
- Validation: settings
- Orchestration: task dispatch
- Core: none
- Persistence: broker (Redis)
- External / OS: Celery, Redis
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from .settings_adapter import get_gateway_settings


# REUSABLE IN STANDALONE — copy only if the standalone app actually adopts Celery.
def get_celery_broker_url() -> str:
    """Return the configured broker URL, normally the shared Redis instance."""
    settings = get_gateway_settings()
    return settings.celery_broker_url.strip() or settings.redis_url.strip() or "redis://localhost:6379/0"


# REUSABLE IN STANDALONE — copy only with a real distributed-worker need; omit for MVP synchronous work.
def create_celery_app(name: str) -> Any:
    """Create a Celery app at the infrastructure boundary."""
    try:
        from celery import Celery
    except ImportError as error:
        raise RuntimeError("Install celery to enable production background jobs") from error
    return Celery(name, broker=get_celery_broker_url(), backend=get_celery_broker_url())


# REUSABLE IN STANDALONE — copy only together with the Celery worker boundary.
def publish_task(celery_app: Any, task_name: str, payload: dict[str, Any]) -> Any:
    """Publish one named task without exposing broker calls to application code."""
    if not task_name.strip():
        raise ValueError("task_name is required")
    return celery_app.send_task(task_name, kwargs={"payload": payload})
