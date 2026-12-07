"""Shared event and background-job boundary.

Analogy: an inbox tray on a desk. Work items go into the tray; a worker
picks them up one at a time. The tray decouples "who produces work" from
"who does the work", so a slow job never blocks the person who submitted it.

Layers touched:
- Boundary: worker loop
- Validation: payload shape
- Orchestration: enqueue/dequeue
- Core: none
- Persistence: in-memory queue (Queue)
- External / OS: Celery binding is separate
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from queue import Queue
from typing import Any
from .settings_adapter import get_gateway_settings


@dataclass(frozen=True)
class DomainEvent:
    """Serializable event envelope shared by API and worker boundaries."""

    name: str
    payload: dict[str, Any]
    event_id: str
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class InMemoryEventQueue:
    """Deterministic local queue; production workers should use Celery/Redis."""

    def __init__(self) -> None:
        self._queue: Queue[DomainEvent] = Queue()

    def publish(self, event: DomainEvent) -> None:
        if not event.name.strip() or not event.event_id.strip():
            raise ValueError("event name and event_id are required")
        self._queue.put(event)

    def receive(self) -> DomainEvent:
        return self._queue.get()


_LOCAL_EVENT_QUEUE = InMemoryEventQueue()


# REUSABLE IN STANDALONE — copy only for a local app with background workers;
# omit it for synchronous MVP flows that have no event/worker requirement.
def publish_domain_event(name: str, payload: dict[str, Any], event_id: str) -> DomainEvent:
    """Publish locally or through Celery when production configuration enables it."""
    # Build the stable envelope before selecting infrastructure so local and
    # production paths carry the same event identity and payload shape.
    event = DomainEvent(name=name, payload=payload, event_id=event_id)
    settings = get_gateway_settings()
    if settings.celery_broker_url.strip() or settings.redis_url.strip():
        from .celery_adapter import create_celery_app, publish_task
        # Send only serializable fields; a queue worker cannot share Python
        # object references from this API process.
        publish_task(create_celery_app("project_rm"), name, {"event": event.payload, "event_id": event.event_id})
        return event
    _LOCAL_EVENT_QUEUE.publish(event)
    return event


# STANDALONE IF BACKGROUND WORKERS ARE ADOPTED — keep this commented counterpart.
# Most standalone MVPs omit it and call the synchronous use case directly; add
# the event boundary only after a documented worker/background requirement.
#
# def publish_domain_event(name: str, payload: dict[str, Any], event_id: str) -> DomainEvent:
#     """Publish a standalone background event through its selected backend."""
#     ...
