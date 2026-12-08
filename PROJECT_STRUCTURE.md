# AI Provider Gateway — Project Structure and Vertical Slices

## Product outcome and scope

Provide a reusable, provider-agnostic Python boundary for AI connectivity and reliability. The gateway is a dependency used by consuming applications; it is not a chatbot, agent framework, or multi-step task orchestrator.

### Owns
- Provider configuration, readiness and selection.
- OpenAI-compatible provider calls and normalized capability dispatch.
- Cache, bounded retry, rate-limit, quota and idempotency adapters.
- Optional queue publishing, security, observability and incident helpers.

### Does not own
- User objective interpretation, task planning, agent selection or delegation.
- Bot/agent run state, multi-step workflow coordination or result aggregation.
- Product prompts, domain policy, authorization, billing or application persistence.
- Consumer task registration and worker lifecycle.

For SoloPilot, the gateway supplies model connectivity. SoloPilot's planned `platform/orchestration` owns controlled workflow coordination; the gateway must not absorb that responsibility.

## Architecture

```text
consumer capability
    -> public gateway contract
        -> request validation and capability dispatch
            -> provider adapter
            -> cache / retry / rate / quota
            -> consumer fallback
        -> optional idempotency / queue / operations adapters
```

- `adapters/ai_adapter.py`: provider settings, readiness, selection and generic OpenAI-compatible operations. No consumer product imports.
- `application/director.py`: generic provider dispatch, alternate-provider attempts, cache and fallback boundaries.
- `domain/quota.py`: process-local rate and usage primitives for development.
- `domain/validation.py`: validates capability request fields and quota/rate bounds before dispatch.
- `adapters/redis_adapter.py`: shared cache, atomic idempotency, distributed rate limits and quota accounting.
- `adapters/idempotency_adapter.py`: local atomic claim/complete/release contract and store factory.
- `adapters/celery_adapter.py` and `queue_adapter.py`: optional task/event publishing only.
- `adapters/interface_adapter.py`: consumer-facing contract and stable integration notes.

## Vertical slices

### 1. Request an optional provider capability

- **Boundary:** `adapters/interface_adapter.request_ai_capability` and `application.director.request_capability`.
- **Flow:** consumer request -> validation -> cache lookup -> rate/quota controls -> primary provider -> configured alternates -> consumer fallback.
- **Failure behavior:** known provider/transport/quota failures may advance to the next candidate. Unexpected programming errors and configuration failures propagate.
- **Evidence:** `tests/test_director_contract.py`, `tests/test_provider_contract.py`, `tests/test_retry_contract.py`.

### 2. Reuse cached results and enforce limits

- **Boundary:** `CacheAdapter`, `SlidingWindowRateLimiter`, `QuotaMonitor`, Redis equivalents.
- **Flow:** scoped prompt digest -> cache hit or provider path -> usage accounting -> best-effort cache write.
- **Failure behavior:** cache backend failures are bypassed; configured Redis rate/quota failures fail closed. Local counters are single-process only.
- **Redis rate semantics:** atomic fixed-duration window, not a true rolling sliding window.
- **Quota semantics:** cumulative counter until reset; period/window policy is consumer-owned.
- **Evidence:** `tests/test_director_contract.py`, `tests/test_reliability_contract.py`, `tests/test_redis_integration.py`.

### 3. Claim and complete idempotent operations

- **Boundary:** `idempotency_adapter.create_idempotency_store`, `claim`, `complete`, `release`.
- **Flow:** atomically claim operation/key -> execute consumer operation -> complete with result; release only when the current owner is abandoning work.
- **Redis behavior:** `SET NX EX` claim and owner-checked Lua completion/release. Claim TTL defaults to 24 hours.
- **Recovery limit:** expiry permits recovery after a crashed worker but cannot guarantee exactly-once external side effects. Consumers need reconciliation when a side effect may have succeeded before result persistence.
- **Local behavior:** in-memory claims are atomic only within one process and disappear on restart.
- **Evidence:** `tests/test_idempotency_claims.py`, `tests/test_redis_integration.py`.

### 4. Publish background work and operate controls

- **Boundary:** `queue_adapter.publish_domain_event`, `celery_adapter.publish_task`, security and observability adapters.
- **Flow:** consumer publishes a serializable named task/event -> consumer-owned worker receives and executes the registered handler.
- **Ownership:** the consuming deployment registers handlers, configures routing and runs workers. The gateway does not own bot/task handlers.
- **Evidence:** `tests/test_reliability_contract.py`, `tests/test_production_bindings.py`, `tests/test_celery_integration.py`.

## Production configuration

- AI: `PROJECT_AI_PROVIDER`, `PROJECT_AI_API_KEY`, optional `PROJECT_AI_BASE_URL`, `PROJECT_AI_MODEL`.
- Redis: `PROJECT_REDIS_URL`; enables shared cache, idempotency, rate and quota controls.
- Celery: `PROJECT_CELERY_BROKER_URL`, defaulting to the Redis URL.
- Optional SDKs: `openai`, `redis`, `celery`, and `fastapi` extras.

When Redis is configured, the gateway must not silently fall back to local rate/quota state if Redis is unavailable. Deployment health checks and alerting should surface that outage.

## Verification and limits

- Unit tests cover deterministic dispatch, provider fallback, cache recovery, exception boundaries, local idempotency and retry semantics.
- Redis integration tests exercise atomic claims, distributed rate limiting and quota enforcement against a real Redis service.
- Celery integration tests publish a registered consumer task through a real Redis broker and run a worker.
- Routine CI does not make paid live-provider calls. Provider compatibility and real credentials must be verified in a controlled deployment.
- Tests do not prove exactly-once external side effects, production capacity, multi-region consistency, or a consumer's authorization correctness.

## Maintenance rules

- Keep consumer business rules and bot capabilities outside this repository.
- Keep orchestration limited to provider capability dispatch. Do not add task planning, agent registry, bot selection or workflow state here.
- Update this document when provider contracts, Redis semantics, idempotency recovery or worker integration changes.
