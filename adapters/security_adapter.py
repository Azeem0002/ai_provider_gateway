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
import hashlib
from collections import deque
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any
from .settings_adapter import get_gateway_settings

_SECRET_FIELDS = {
    "password", "passwd", "token", "accesstoken", "refreshtoken", "idtoken",
    "apikey", "clientsecret", "webhooksecret", "signingsecret", "secret",
    "authorization", "cookie", "setcookie", "privatekey", "recoveryphrase",
}
_MAX_LOCAL_RATE_LIMIT_IDENTITIES = 10_000
_RATE_LIMIT_INCREMENT_SCRIPT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
return count
"""


# SECURITY TYPE: atomic Redis counter initialization and expiry.
def _redis_increment_with_expiry(client: Any, key: str, window_seconds: int) -> int:
    """Increment a distributed counter and set its TTL atomically when supported."""
    evaluator = getattr(client, "eval", None)
    if callable(evaluator):
        return int(evaluator(_RATE_LIMIT_INCREMENT_SCRIPT, 1, key, window_seconds))
    # Minimal injected counter doubles used by local contract tests may expose
    # only incr/expire. The production Redis client created below supports EVAL.
    count = int(client.incr(key))
    if count == 1:
        client.expire(key, window_seconds)
    return count


# SECURITY TYPE: recursive credential redaction for diagnostic payloads.
# REUSABLE IN STANDALONE — copy unchanged; secret-safe logging is generic infrastructure.
def redact_secrets(payload: dict[str, Any]) -> dict[str, Any]:
    """Return a copy with common credential fields redacted at every nesting level."""
    def clean(value: Any, ancestors: frozenset[int], depth: int) -> Any:
        if depth > 32:
            return "[REDACTED: nesting limit]"
        if isinstance(value, dict):
            identity = id(value)
            if identity in ancestors:
                return "[REDACTED: recursive value]"
            nested_ancestors = ancestors | {identity}
            cleaned: dict[Any, Any] = {}
            for key, item in value.items():
                normalized_key = "".join(character for character in str(key).casefold() if character.isalnum())
                cleaned[key] = (
                    "[REDACTED]" if normalized_key in _SECRET_FIELDS
                    else clean(item, nested_ancestors, depth + 1)
                )
            return cleaned
        if isinstance(value, list):
            identity = id(value)
            if identity in ancestors:
                return "[REDACTED: recursive value]"
            nested_ancestors = ancestors | {identity}
            return [clean(item, nested_ancestors, depth + 1) for item in value]
        if isinstance(value, tuple):
            identity = id(value)
            if identity in ancestors:
                return "[REDACTED: recursive value]"
            nested_ancestors = ancestors | {identity}
            return tuple(clean(item, nested_ancestors, depth + 1) for item in value)
        return value

    # SECURITY TYPE: recursive secret removal for nested log payloads. This
    # is defense-in-depth; callers must still avoid logging sensitive content.
    return clean(payload, frozenset(), 0)


# REUSABLE IN STANDALONE — copy for HTTP/job tracing; omit only if the app has no request logging.
def require_request_id(value: str) -> str:
    """Accept a bounded request identifier for logs and tracing."""
    # Remove harmless surrounding whitespace before enforcing one bounded,
    # log-safe alphabet. This blocks newline/control-character log injection.
    cleaned = value.strip()
    if not 1 <= len(cleaned) <= 128 or not re.fullmatch(r"[A-Za-z0-9._:-]+", cleaned):
        raise ValueError("request id contains invalid characters or length")
    return cleaned


# SECURITY TYPE: request-abuse throttling with bounded local state or shared Redis counters.
class SlidingWindowRateLimiter:
    """Rate limit requests without allowing attacker-chosen keys to grow memory.

    Local mode is for development/single-process use. When its identity table is
    full, a new identity is denied until stale buckets can be discarded. Redis
    mode hashes identities so raw client addresses do not appear in key names.
    """

    def __init__(self, limit: int, window_seconds: int, *, policy_name: str = "default") -> None:
        if limit <= 0 or window_seconds <= 0:
            raise ValueError("limit and window_seconds must be greater than zero")
        if not isinstance(policy_name, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", policy_name):
            raise ValueError("policy_name must be 1-64 safe identifier characters")
        self.limit = limit
        self.window = timedelta(seconds=window_seconds)
        self.policy_name = policy_name
        self._policy_digest = hashlib.sha256(policy_name.encode("utf-8")).hexdigest()[:16]
        # Local memory makes tests and one-process development deterministic;
        # production must use Redis so workers share one attacker allowance.
        self._attempts: dict[str, deque[datetime]] = {}
        self._lock = Lock()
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
        if not isinstance(identity, str) or not identity or len(identity) > 256:
            return False
        identity = identity.strip()
        if not identity:
            return False
        identity_digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        if self._redis_client is not None:
            # Redis INCR is atomic across API workers. This deliberately uses
            # fixed windows: it is simple, shared, and prevents each worker
            # from independently granting the same attacker a full allowance.
            key = f"rate-limit:{self._policy_digest}:{self.window.total_seconds()}:{identity_digest}"
            count = _redis_increment_with_expiry(
                self._redis_client, key, int(self.window.total_seconds())
            )
            return count <= self.limit
        # Use timezone-aware UTC timestamps so expiry comparisons cannot fail
        # when machines have different local time zones.
        now = datetime.now(timezone.utc)
        with self._lock:
            attempts = self._attempts.get(identity_digest)
            if attempts is None:
                if len(self._attempts) >= _MAX_LOCAL_RATE_LIMIT_IDENTITIES:
                    # SECURITY TYPE: resource-exhaustion defense. Evict only
                    # expired counters; if all identities are active, fail
                    # closed for new identities rather than grow unbounded.
                    expired = [
                        key for key, bucket in self._attempts.items()
                        if not bucket or now - bucket[-1] >= self.window
                    ]
                    for key in expired:
                        del self._attempts[key]
                    if len(self._attempts) >= _MAX_LOCAL_RATE_LIMIT_IDENTITIES:
                        return False
                attempts = self._attempts[identity_digest] = deque()
            while attempts and now - attempts[0] >= self.window:
                attempts.popleft()
            if len(attempts) >= self.limit:
                return False
            attempts.append(now)
            return True


# REUSABLE IN STANDALONE — copy for a local FastAPI service; no multi-product
# registry is involved, but configure trusted proxies before production use.
# SECURITY TYPE: HTTP boundary rate limiting and emergency lockdown enforcement.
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
    auth_limiter = SlidingWindowRateLimiter(
        limit=min(10, limiter.limit),
        window_seconds=limiter.window.seconds,
        policy_name=f"{limiter._policy_digest}:auth",
    )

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
