"""Shared security primitives and threat-model boundaries.

Analogy: a bouncer at the door plus a speed bump on the road. The bouncer
(rate limiter) stops too many requests from one IP; the speed bump (size
limits) keeps one giant payload from hogging memory. Neither is the whole
security story — they are the cheap, shared first line.

Layers touched:
- Boundary: HTTP middleware hooks (optional)
- Validation: input size / rate checks
- Orchestration: none
- Core: none
- Persistence: none
- External / OS: none
"""

from __future__ import annotations

import re
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Any
from .settings_adapter import get_gateway_settings

_SECRET_FIELDS = {"password", "token", "access_token", "refresh_token", "api_key", "secret"}


# REUSABLE IN STANDALONE — copy unchanged; secret-safe logging is generic infrastructure.
def redact_secrets(payload: dict[str, Any]) -> dict[str, Any]:
    """Return logging-safe data without exposing credential-like fields."""
    # Build a new mapping so callers retain their original request data while
    # logs replace known secret fields. This is intentionally a shallow guard:
    # callers must not put nested credentials into general-purpose log payloads.
    return {key: ("[REDACTED]" if key.casefold() in _SECRET_FIELDS else value) for key, value in payload.items()}


# REUSABLE IN STANDALONE — copy for HTTP/job tracing; omit only if the app has no request logging.
def require_request_id(value: str) -> str:
    """Accept a bounded request identifier for logs and tracing."""
    # Remove harmless surrounding whitespace before enforcing one bounded,
    # log-safe alphabet. This blocks newline/control-character log injection.
    cleaned = value.strip()
    if not 1 <= len(cleaned) <= 128 or not re.fullmatch(r"[A-Za-z0-9._:-]+", cleaned):
        raise ValueError("request id contains invalid characters or length")
    return cleaned


class SlidingWindowRateLimiter:
    """Rate limiter that uses Redis automatically when production config enables it."""

    def __init__(self, limit: int, window_seconds: int) -> None:
        if limit <= 0 or window_seconds <= 0:
            raise ValueError("limit and window_seconds must be greater than zero")
        self.limit = limit
        self.window = timedelta(seconds=window_seconds)
        # Local memory makes tests and one-process development deterministic;
        # production must use Redis so workers share one attacker allowance.
        self._attempts: dict[str, deque[datetime]] = defaultdict(deque)
        self._redis_client = None
        # Choose the distributed store only when deployment explicitly enables
        # it, avoiding a Redis dependency for local single-process runs.
        if get_gateway_settings().redis_url.strip():
            from .redis_adapter import create_redis_client

            self._redis_client = create_redis_client()

    def allow(self, identity: str) -> bool:
        # Branched flow:
        #   Redis configured? --yes--> shared fixed-window INCR -> within limit?
        #                    --no---> local rolling deque window -> within limit?
        if self._redis_client is not None:
            # Redis INCR is atomic across API workers. This deliberately uses
            # fixed windows: it is simple, shared, and prevents each worker
            # from independently granting the same attacker a full allowance.
            key = f"rate-limit:{self.window.total_seconds()}:{identity}"
            count = self._redis_client.incr(key)
            if count == 1:
                self._redis_client.expire(key, int(self.window.total_seconds()))
            return count <= self.limit
        # Use timezone-aware UTC timestamps so expiry comparisons cannot fail
        # when machines have different local time zones.
        now = datetime.now(timezone.utc)
        attempts = self._attempts[identity]
        while attempts and now - attempts[0] >= self.window:
            attempts.popleft()
        if len(attempts) >= self.limit:
            return False
        attempts.append(now)
        return True


# REUSABLE IN STANDALONE — copy for a local FastAPI service; no multi-product
# registry is involved, but configure trusted proxies before production use.
def install_fastapi_security_middleware(app: Any, limiter: SlidingWindowRateLimiter) -> None:
    """Install a bounded request limiter at the HTTP trust boundary.

    The middleware intentionally uses the client host as its MVP identity. A
    production deployment behind a proxy must configure trusted proxy handling
    before replacing this with forwarded-header identity data.
    """
    from fastapi import Request
    from fastapi.responses import JSONResponse
    from .incident_response_adapter import is_path_allowed_during_lockdown, is_emergency_lockdown_enabled, send_incident_alert
    # Authentication routes get the stricter of ten requests or the product's
    # normal limit, limiting password/Google-token guessing without changing
    # application authorization rules.
    auth_limiter = SlidingWindowRateLimiter(limit=min(10, limiter.limit), window_seconds=limiter.window.seconds)

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        if is_emergency_lockdown_enabled() and not is_path_allowed_during_lockdown(request.url.path):
            # Recovery learning note: first set lockdown, then rotate JWT,
            # Stripe, SMTP, database, and provider credentials; inspect audit
            # logs/backups; deploy clean credentials; only then unset lockdown.
            send_incident_alert(str(getattr(app, "title", "project_rm")), "emergency_lockdown_active")
            return JSONResponse(status_code=503, content={"detail": "Service temporarily unavailable"})
        # The socket peer is safe only until a trusted proxy is introduced;
        # never trust a user-supplied forwarded header by default.
        identity = request.client.host if request.client else "unknown"
        # Credential endpoints deserve a much smaller allowance than normal
        # reads: this is a reusable brute-force defense without forcing a
        # third-party CAPTCHA before the product has public traffic.
        is_auth_attempt = request.url.path in {"/register", "/login", "/signin", "/auth/google", "/password-reset/request", "/password-reset/confirm"}
        active_limiter = auth_limiter if is_auth_attempt else limiter
        if not active_limiter.allow(identity):
            return JSONResponse(status_code=429, content={"detail": "Too many requests"})
        return await call_next(request)


# STANDALONE IF A PUBLIC HTTP API IS ADOPTED — a public standalone FastAPI
# application can copy `redact_secrets`, `require_request_id`,
# `SlidingWindowRateLimiter`, and this middleware unchanged. Omit this entire
# HTTP layer for a local CLI-only app; it has no hostile network caller to rate
# limit. Do not replace server rate limits with frontend checks.
