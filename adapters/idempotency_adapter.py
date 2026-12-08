"""Idempotency stores with explicit in-progress claims and ownership."""

from __future__ import annotations

from dataclasses import dataclass
from threading import RLock
from typing import Any
from .settings_adapter import get_gateway_settings


@dataclass(frozen=True)
class IdempotencyRecord:
    operation: str
    response: Any = None
    status: str = "completed"
    owner_token: str | None = None


class InMemoryIdempotencyStore:
    """Single-process implementation; claims are atomic within this process."""

    def __init__(self) -> None:
        self._records: dict[tuple[str, str], IdempotencyRecord] = {}
        self._lock = RLock()

    @staticmethod
    def _validate(operation: str, key: str) -> None:
        if not operation.strip() or not key.strip():
            raise ValueError("operation and idempotency key are required")

    def get(self, operation: str, key: str) -> IdempotencyRecord | None:
        with self._lock:
            return self._records.get((operation, key))

    def claim(self, operation: str, key: str, owner_token: str) -> bool:
        self._validate(operation, key)
        if not owner_token.strip():
            raise ValueError("owner_token is required")
        with self._lock:
            identity = (operation, key)
            if identity in self._records:
                return False
            self._records[identity] = IdempotencyRecord(
                operation=operation, status="in_progress", owner_token=owner_token
            )
            return True

    def complete(self, operation: str, key: str, owner_token: str, response: Any) -> IdempotencyRecord:
        self._validate(operation, key)
        with self._lock:
            identity = (operation, key)
            current = self._records.get(identity)
            if current is None or current.status != "in_progress" or current.owner_token != owner_token:
                raise RuntimeError("idempotency claim is missing or owned by another request")
            record = IdempotencyRecord(operation=operation, response=response)
            self._records[identity] = record
            return record

    def release(self, operation: str, key: str, owner_token: str) -> bool:
        self._validate(operation, key)
        with self._lock:
            identity = (operation, key)
            current = self._records.get(identity)
            if current is None or current.status != "in_progress" or current.owner_token != owner_token:
                return False
            del self._records[identity]
            return True

    def save(self, operation: str, key: str, response: Any) -> IdempotencyRecord:
        """Backward-compatible first-completed-result storage."""
        self._validate(operation, key)
        with self._lock:
            identity = (operation, key)
            existing = self._records.get(identity)
            if existing is not None:
                if existing.status == "completed":
                    return existing
                raise RuntimeError("cannot overwrite an in-progress idempotency claim")
            record = IdempotencyRecord(operation, response)
            self._records[identity] = record
            return record


def create_idempotency_store() -> Any:
    """Select Redis when configured; otherwise use the local single-process store."""
    if get_gateway_settings().redis_url.strip():
        from .redis_adapter import RedisIdempotencyStore
        return RedisIdempotencyStore()
    return InMemoryIdempotencyStore()
