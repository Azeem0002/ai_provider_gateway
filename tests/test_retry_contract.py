from ai_provider_gateway.adapters.retry_adapter import retry_transient


def test_retry_transient_repeats_only_transient_failures() -> None:
    attempts = 0

    def operation() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise TimeoutError("temporary")
        return "ok"

    assert retry_transient(operation, attempts=3, delay_seconds=0) == "ok"
    assert attempts == 3
