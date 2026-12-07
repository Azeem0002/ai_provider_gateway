"""Shared correlation-aware observability helpers.

Analogy: a name tag that follows a customer through every department. Each
log line stamps the same correlation id, so when something breaks you can
grep one id and see the whole journey across services.

Layers touched:
- Boundary: middleware/logging
- Validation: none
- Orchestration: context propagation
- Core: none
- Persistence: none
- External / OS: logging, time
"""

from __future__ import annotations

import logging
import time
from contextlib import contextmanager
from contextvars import ContextVar
from collections.abc import Iterator
from uuid import uuid4

_correlation_id: ContextVar[str] = ContextVar("correlation_id", default="")


# REUSABLE IN STANDALONE — copy unchanged; one application still needs safe logging.
def configure_observability(name: str) -> logging.Logger:
    """Return a named logger with one safe, reusable application boundary."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())
    return logger


# REUSABLE IN STANDALONE — copy when requests/jobs need correlation in local logs.
def get_correlation_id() -> str:
    """Return the current request/job correlation identifier."""
    return _correlation_id.get()


@contextmanager
# REUSABLE IN STANDALONE — copy when operation timing/failure logs are useful.
def observe_operation(logger: logging.Logger, operation: str) -> Iterator[str]:
    """Log operation start/failure/completion with elapsed time."""
    token = _correlation_id.set(get_correlation_id() or uuid4().hex)
    started = time.perf_counter()
    try:
        logger.info("operation_started", extra={"operation": operation, "correlation_id": get_correlation_id()})
        yield get_correlation_id()
    except Exception:
        logger.exception("operation_failed", extra={"operation": operation, "correlation_id": get_correlation_id()})
        raise
    finally:
        logger.info("operation_finished", extra={"operation": operation, "correlation_id": get_correlation_id(), "elapsed_ms": round((time.perf_counter() - started) * 1000, 2)})
        _correlation_id.reset(token)


# REUSABLE IN STANDALONE — copy for FastAPI; omit for a standalone CLI with no HTTP boundary.
def install_fastapi_observability_middleware(app: object, logger: logging.Logger) -> None:
    """Attach a correlation ID to each HTTP request and response."""
    from fastapi import Request

    @app.middleware("http")
    async def observability_middleware(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or uuid4().hex
        token = _correlation_id.set(request_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            logger.info("http_request", extra={"method": request.method, "path": request.url.path, "status": getattr(locals().get("response"), "status_code", 500), "correlation_id": request_id, "elapsed_ms": round((time.perf_counter() - started) * 1000, 2)})
            _correlation_id.reset(token)
