# Shared vs Standalone File Map: `ai_provider_gateway`

| File | Classification |
| --- | --- |
| `interface_adapter.py`, `tests/test_provider_contract.py`, `tests/test_production_bindings.py` | Shared gateway contract and tests. |
| `ai_adapter.py` | Mixed: shared provider selection plus optional standalone AI support. |
| `cache_adapter.py`, `celery_adapter.py`, `idempotency_adapter.py`, `incident_response_adapter.py`, `observability_adapter.py`, `queue_adapter.py`, `redis_adapter.py`, `retry_adapter.py`, `security_adapter.py` | Reusable or optional standalone infrastructure. |
| `tests/test_reliability_contract.py`, `tests/test_retry_contract.py` | Shared tests; adapt for a standalone app. |
