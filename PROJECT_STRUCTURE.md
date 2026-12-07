# AI Provider Gateway — Project Structure and Vertical Slices

## Product and scope

- **Product outcome:** Give `project_rm` consumers shared provider selection, optional AI capability dispatch, and reusable reliability/security adapters.
- **Primary users/consumers:** Python services in `project_rm`; this library has no end-user UI or standalone HTTP application.
- **Current boundaries:** Python package operations, optional FastAPI middleware, and optional Celery worker/broker bindings.
- **Persistence and state:** In-memory caches, counters, queues, idempotency records, and incident alert throttling by default. Optional Redis backs shared cache/idempotency/rate limits; Celery uses Redis as a broker when configured. No relational database is owned here.
- **Status and evidence:** Deterministic provider selection and local reliability contracts are covered by project tests. Live OpenAI-compatible, Redis, Celery, and consumer-specific behavior requires deployment-level verification.

## Architecture and ownership

```text
consumer use case -> public gateway contract -> request validation and shared orchestration
                                              ├-> provider adapter / local fallback
                                              ├-> cache, retry, rate, quota, idempotency
                                              ├-> queue, observability, security, incident adapters
                                              └-> typed or caller-defined result
```

`adapters/interface_adapter.py` documents the consumer contract. `adapters/ai_adapter.py` owns provider configuration/readiness and also contains AdBot-specific campaign creative policy; that policy is not generic gateway behavior. `application/director.py` owns optional capability dispatch, cache lookup, rate/quota accounting, bounded retries, alternate providers, and local fallback. `domain/quota.py` owns process-local rate and usage counters. Adapter modules own external I/O or technical reliability boundaries. Consumer products continue to own domain prompts, user-facing outcomes, authorization, billing decisions, and deterministic business rules.

The in-memory idempotency adapter stores first-completed results but does not provide an atomic claim across a multi-step `get -> execute -> save` sequence. Consumers must use a persistence-backed atomic event claim for correctness-sensitive concurrent webhooks. Redis-backed storage shares completed results across workers but its current `get`/`save` contract still does not itself claim in-progress work.

## User-facing vertical slices

Slices describe consumer outcomes, not screens. The order prioritizes the primary capability, then reliability and operational controls needed by adopters. CORE is a useful guarded capability dispatch; RELEASE includes reuse and operational controls. Queueing is optional where consumers require background execution.

### 1. Request an optional provider capability

- **Priority rank:** 1 of 5 (high).
- **Outcome:** A consumer requests a provider-backed result and receives that result or its deterministic local fallback.
- **Boundary/contract:** `ai_provider_gateway.adapters.interface_adapter::request_ai_capability`; lower-level generic contract `application.director::request_capability`.
- **Entry point and path:** consumer adapter -> `adapters/interface_adapter.py::request_ai_capability` -> `application/director.py::request_ai_capability` -> `request_capability` -> configured provider or consumer fallback -> result.
- **Guard/failure:** `request_capability` rejects blank bot/capability/prompt and non-positive limits. Provider failures are logged and proceed through alternate providers before local fallback. Fallback itself may fail and is not guaranteed to return a result.
- **Evidence:** `tests/test_provider_contract.py::test_provider_contract_exposes_deterministic_fallback`, `tests/test_retry_contract.py::test_retry_transient_repeats_only_transient_failures`.
- **Status:** `implemented`; live provider calls are environment-gated.

### 2. Reuse a cached result and enforce local provider limits

- **Priority rank:** 2 of 5 (high).
- **Outcome:** A consumer avoids repeated provider work when a matching unexpired result exists and applies provider rate/usage controls on cache misses.
- **Boundary/contract:** `application.director::request_capability`, `cache_adapter.py::create_cache_adapter`, `domain/quota.py::SlidingWindowRateLimiter` and `QuotaMonitor`.
- **Entry point and path:** `request_capability` -> scoped prompt-digest cache key -> cache hit return, or miss -> rate limiter/quota counter -> retry/provider path -> cache write.
- **Guard/failure:** Cache errors do not discard a successful provider result; provider failures continue to alternate/fallback behavior. In-memory controls are process-local; Redis rate limiting uses shared fixed-window counters, while the core AI limiter remains process-local.
- **Evidence:** `tests/test_reliability_contract.py::test_cache_and_idempotency_contracts`, `tests/test_reliability_contract.py::test_rate_limiter_uses_one_shared_redis_counter_when_configured`.
- **Status:** `implemented`; cross-worker cache/rate behavior depends on Redis configuration.

> **CORE CHECKPOINT — after slice 2.** Consumers can request an optional result with a deterministic fallback and reduce duplicate provider calls while applying configured local limits.

### 3. Reuse a completed idempotency result

- **Priority rank:** 3 of 5 (high).
- **Outcome:** A consumer can look up and preserve the first completed response for a scoped operation/key pair.
- **Boundary/contract:** `idempotency_adapter.py::create_idempotency_store`, `InMemoryIdempotencyStore::get/save`, and `redis_adapter.py::RedisIdempotencyStore`.
- **Entry point and path:** consumer operation -> store `get(operation, key)` -> perform work on miss -> `save(operation, key, response)` -> later read returns saved result.
- **Guard/failure:** Blank operation/key values are rejected by `save`, and later saves preserve the first response. The separate calls do not provide an atomic in-progress claim; concurrent duplicate work must be guarded by a database/event claim at the consumer boundary.
- **Evidence:** `tests/test_reliability_contract.py::test_cache_and_idempotency_contracts`.
- **Status:** `partial` for concurrency-safe command execution; suitable for completed-result reuse, not a standalone exactly-once guarantee.

### 4. Publish background work and operate incident controls

- **Priority rank:** 4 of 5 (medium).
- **Outcome:** A consumer can publish a serializable event to the local queue or configured Celery broker and use shared observability/security/lockdown helpers around its service boundary.
- **Boundary/contract:** `queue_adapter.py::publish_domain_event`, `celery_adapter.py::publish_task`, `adapters/observability_adapter.py`, `adapters/security_adapter.py`, and `adapters/incident_response_adapter.py`.
- **Entry point and path:** consumer -> `publish_domain_event` -> `DomainEvent` -> local queue or Celery task; HTTP adopters install middleware and call security/observability helpers at their API boundary.
- **Guard/failure:** Event name/ID and task name must be non-empty. Lockdown is deployment-configured and allows only `/health`. The local queue is process memory and is not durable; production durability requires an independently operated Celery/Redis worker deployment.
- **Evidence:** `tests/test_reliability_contract.py::test_queue_security_and_observability_contracts`, `test_emergency_lockdown_is_explicit_and_keeps_only_health_available`, `test_incident_alert_sends_minimal_payload_and_deduplicates`, and `tests/test_production_bindings.py::test_production_backend_defaults_are_configurable`.
- **Status:** `implemented` for local bindings; durable queueing and live incident delivery are environment-gated.

> **RELEASE CHECKPOINT — after slice 4.** Consumers have provider fallback, reuse controls, shared operational safeguards, and optional queue integration. Production readiness still depends on each consumer verifying its own auth, persistence, provider configuration, Redis/Celery operations, and failure recovery.

### 5. Generate AdBot campaign creatives

- **Priority rank:** 5 of 5 (low).
- **Outcome:** AdBot turns its campaign request and location demand signals into platform-limited creative drafts.
- **Boundary/contract:** `adapters/ai_adapter.py::generate_campaign_creatives`.
- **Entry point and path:** AdBot campaign workflow -> `adapters/ai_adapter.py::generate_campaign_creatives` -> AdBot-specific creative helpers -> `AdCreative` results.
- **Guard/failure:** Duplicate locations are skipped and platform headline length is bounded. This is AdBot product policy retained in the shared repo, not a generic capability for unrelated consumers.
- **Evidence:** No focused AdBot creative test is included in this gateway’s test suite; see the AdBot-owned tests for current coverage.
- **Status:** `implemented` in source; focused cross-product evidence should be maintained by AdBot.

## Project tree

```text
ai_provider_gateway/
├── __init__.py
├── domain/quota.py
├── application/director.py
├── adapters/
│   ├── ai_adapter.py
│   ├── cache_adapter.py
│   ├── celery_adapter.py
│   ├── idempotency_adapter.py
│   ├── incident_response_adapter.py
│   ├── interface_adapter.py
│   ├── observability_adapter.py
│   ├── queue_adapter.py
│   ├── redis_adapter.py
│   ├── retry_adapter.py
│   ├── security_adapter.py
│   └── settings_adapter.py
├── tests/
│   └── test_*.py
└── pyproject.toml + uv.lock
```

## Integrations and operations

- **AI provider:** Set `PROJECT_AI_PROVIDER`, `PROJECT_AI_API_KEY`, optional `PROJECT_AI_BASE_URL`, and `PROJECT_AI_MODEL`. `deterministic` requires no paid provider. OpenAI-compatible live calls require the optional SDK and a compatible endpoint.
- **Redis:** Set `PROJECT_REDIS_URL` for shared cache, completed idempotency records, and shared HTTP limiter counters. Core AI request rate/quota counters and incident-alert deduplication are process-local even when Redis is configured.
- **Celery:** Set `PROJECT_CELERY_BROKER_URL` or use the Redis URL fallback; install the Celery extra and operate a separate worker. The code publishes task names but consumers/deployments must register and operate their workers.
- **Security/observability:** FastAPI middleware is optional and installed by consumers. Behind a reverse proxy, configure trusted proxy handling before using forwarded client addresses. Lockdown and alert webhook configuration are deployment-owned.
- **Verification boundary:** Local tests use fakes and in-memory stores. No live provider, Redis, Celery worker, cross-process rate enforcement, or production capacity result is asserted by the local suite.

## Study order

1. `README.md` and `adapters/interface_adapter.py::get_frontend_contract`.
2. Trace `adapters/interface_adapter.py::request_ai_capability` through `application/director.py`.
3. Read `tests/test_provider_contract.py` and `tests/test_retry_contract.py`.
4. Study cache/idempotency/queue adapters and `tests/test_reliability_contract.py`.
5. Read Redis/Celery bindings, security, observability, incident response, then consumer-owned integration points.

## Verification checklist

| Claim | Owning code symbol or config | Evidence/test | State or gap |
| --- | --- | --- | --- |
| Provider selection has deterministic fallback | `adapters/ai_adapter.py::provider_name`, `adapters/interface_adapter.py::request_ai_capability` | `tests/test_provider_contract.py::test_provider_contract_exposes_deterministic_fallback` | Local behavior verified; live provider gated |
| Capability requests validate inputs and fallback after provider failure | `application/director.py::request_capability` | `tests/test_retry_contract.py::test_retry_transient_repeats_only_transient_failures` | Input path source-reviewed; full director failure branches lack focused test |
| Cache and idempotency adapters preserve documented results | `adapters/cache_adapter.py`, `adapters/idempotency_adapter.py` | `tests/test_reliability_contract.py::test_cache_and_idempotency_contracts` | Completed-result reuse tested; atomic in-progress claims are not provided |
| Queue, security, and observability helpers work locally | `adapters/queue_adapter.py`, `adapters/security_adapter.py`, `adapters/observability_adapter.py` | `tests/test_reliability_contract.py::test_queue_security_and_observability_contracts` | Local behavior verified |
| Redis and Celery settings resolve | `redis_adapter.py::get_redis_url`, `celery_adapter.py::get_celery_broker_url` | `tests/test_production_bindings.py::test_production_backend_defaults_are_configurable` | Configuration verified; services/worker not live-tested |
| Emergency lockdown leaves health only | `incident_response_adapter.py::is_path_allowed_during_lockdown` | `tests/test_reliability_contract.py::test_emergency_lockdown_is_explicit_and_keeps_only_health_available` | Local behavior verified; deployments must install middleware |

## Evidence and maintenance

- Keep the contract aligned with `adapters/interface_adapter.py::get_frontend_contract` and exported symbols.
- Update this map when public operations, provider configuration, reliability semantics, or consumer integration behavior changes.
- Mark live provider, Redis, Celery, worker, and production scale claims as environment-gated until verified in that environment.
- Treat idempotency as completed-result reuse unless the consumer provides an atomic in-progress claim.
