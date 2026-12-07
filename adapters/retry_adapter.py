"""Shared bounded retry policy for genuinely transient operations.

Analogy: knocking on a door that sometimes sticks. You try a few times with
increasing patience, but you stop after a set number so you do not stand
there forever (bounded retries). You only retry errors that might go away on
their own (transient), not permanent ones.

Layers touched:
- Boundary: none
- Validation: none
- Orchestration: retry loop with backoff
- Core: none
- Persistence: none
- External / OS: sleeps between attempts
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")


# REUSABLE IN STANDALONE — copy for repeat-safe provider I/O; do not use it for
# a local write unless that write has its own idempotency protection.
def retry_transient(operation: Callable[[], T], *, attempts: int = 3, delay_seconds: float = 0.5) -> T:
    """Retry a caller-supplied transient operation with bounded linear delay.

    Callers must pass only operations safe to repeat. Business writes require
    idempotency before using this helper; retrying an unsafe write can duplicate
    payments, messages, or trades.
    """
    if attempts < 1 or delay_seconds < 0:
        raise ValueError("attempts must be positive and delay_seconds cannot be negative")
    # Keep the final provider error so callers receive the useful root cause,
    # rather than a generic retry failure with no recovery information.
    last_error: Exception | None = None
    import time
    for attempt in range(attempts):
        try:
            # The operation itself decides business success; this helper only
            # owns bounded transport recovery and never swallows a result.
            return operation()
        except (TimeoutError, OSError, ConnectionError) as error:
            last_error = error
            if attempt + 1 < attempts:
                # Linear backoff reduces immediate repeat pressure on a sick
                # provider while keeping the maximum delay predictable.
                time.sleep(delay_seconds * (attempt + 1))
    raise last_error or RuntimeError("operation failed")


# STANDALONE IF A REPEAT-SAFE PROVIDER CALL IS ADOPTED — copy `retry_transient` with
# the same signature into a standalone adapter only around provider operations
# that are safe to repeat. There is no smaller standalone equivalent: duplicate
# payments, email, or trades remain dangerous in one application.
