from concurrent.futures import ThreadPoolExecutor

import pytest

from ai_provider_gateway.adapters.idempotency_adapter import InMemoryIdempotencyStore


def test_only_one_concurrent_caller_can_claim_a_key():
    store = InMemoryIdempotencyStore()
    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(
            lambda index: store.claim("report.generate", "same-key", f"owner-{index}"),
            range(12),
        ))
    assert sum(results) == 1


def test_claim_must_be_owned_before_completion():
    store = InMemoryIdempotencyStore()
    assert store.claim("report.generate", "key-1", "owner-a")
    assert not store.claim("report.generate", "key-1", "owner-b")
    with pytest.raises(RuntimeError):
        store.complete("report.generate", "key-1", "owner-b", {"ok": True})
    record = store.complete("report.generate", "key-1", "owner-a", {"ok": True})
    assert record.status == "completed"
    assert store.get("report.generate", "key-1").response == {"ok": True}


def test_only_claim_owner_can_release_and_retry_after_release():
    store = InMemoryIdempotencyStore()
    assert store.claim("operation", "key", "owner-a")
    assert not store.release("operation", "key", "owner-b")
    assert store.release("operation", "key", "owner-a")
    assert store.claim("operation", "key", "owner-b")


def test_completed_result_cannot_be_overwritten():
    store = InMemoryIdempotencyStore()
    first = store.save("operation", "key", {"result": 1})
    second = store.save("operation", "key", {"result": 2})
    assert first == second
