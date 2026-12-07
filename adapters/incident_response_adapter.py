"""Shared, auditable incident controls for project_rm HTTP services.

This is deliberately not a hidden backdoor. Security controls must be easy for
the owner to audit, protected by deployment secrets, and unavailable to normal
application users. Activate the lockdown from your deployment control plane,
not from an HTTP endpoint an attacker could discover or abuse.

Analogy: a fire-alarm pull station behind a locked glass case. Only the
building manager (deployment control plane with a secret) can pull it; a
random visitor cannot. Pulling it locks the doors (lockdown) for safety.

Layers touched:
- Boundary: deployment control plane
- Validation: secret comparison
- Orchestration: lockdown toggle
- Core: none
- Persistence: in-memory flag
- External / OS: none
"""

from __future__ import annotations

import threading
import time

import httpx
from .settings_adapter import get_gateway_settings


_alert_lock = threading.Lock()
_last_alert_at = 0.0


# REUSABLE IN STANDALONE — copy for a deployed HTTP service; omit for a local
# CLI-only tool that has no public routes to freeze during an incident.
def is_emergency_lockdown_enabled() -> bool:
    """Return whether operators have explicitly frozen public app actions."""
    return get_gateway_settings().emergency_lockdown.strip().casefold() in {"1", "true", "yes", "on"}


# REUSABLE IN STANDALONE — copy only when a deployed app has an owner alert webhook.
def send_incident_alert(service_name: str, event: str) -> None:
    """Best-effort off-box alert with a five-minute local deduplication window.

    Set ``PROJECT_INCIDENT_ALERT_WEBHOOK`` to an owner-controlled endpoint
    (for example a Slack/Discord webhook or an alerting service). Never include
    credentials, request bodies, or payment data in this alert.
    """
    global _last_alert_at
    alert_url = get_gateway_settings().incident_alert_webhook.strip()
    if not alert_url:
        return
    now = time.monotonic()
    with _alert_lock:
        if now - _last_alert_at < 300:
            return
        _last_alert_at = now
    payload = {"service": service_name, "event": event, "at_unix": int(time.time())}
    try:
        response = httpx.post(alert_url, json=payload, timeout=3)
        response.raise_for_status()
    except httpx.HTTPError:
        # Alert delivery must never prevent a lockdown. Operators should also
        # monitor their host/platform independently of this best-effort hook.
        return


# REUSABLE IN STANDALONE — copy together with HTTP lockdown; omit for a local CLI-only app.
def is_path_allowed_during_lockdown(path: str) -> bool:
    """Keep only health checks available while emergency lockdown is active."""
    return path == "/health"
