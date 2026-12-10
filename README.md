# AI Provider Gateway

## Project state

- Backlog status: `Pending` until the reliability work is merged and deployment verification is complete.
- Purpose: a provider-agnostic Python integration boundary for applications that need AI provider connectivity and reusable reliability controls.

## Responsibility boundary

The gateway owns:

- Provider configuration, readiness and selection.
- OpenAI-compatible text/classification calls.
- Normalized capability dispatch.
- Cache adapters and bounded transient retries.
- Local and Redis-backed rate/quota controls.
- Atomic idempotency claims and result completion.
- Optional queue/Celery publishing.
- Reusable security, observability and incident-response helpers.

The gateway does **not** own:

- User objective interpretation or multi-step task planning.
- Agent/bot selection, delegation, run state or result aggregation.
- Product prompts, domain policies or business rules.
- Authentication, billing or application databases.
- Consumer task registration and worker lifecycle.

For SoloPilot, the gateway is a provider dependency. SoloPilot's orchestration layer remains responsible for deciding what capability to invoke and under which permissions.

## Public integration contract

- Provider configuration: `adapters/ai_adapter.py`
- Capability dispatch: `application/director.py`
- Consumer-facing handoff: `adapters/interface_adapter.py`
- Local quota primitives: `domain/quota.py`
- Pure capability and quota input rules: `domain/validation.py`
- Redis reliability bindings: `adapters/redis_adapter.py`
- Idempotency contract: `adapters/idempotency_adapter.py`

Consumers supply domain prompts, authorization decisions, deterministic fallbacks and any alternate-provider callables. The gateway does not independently authorize or execute product actions.

## Configuration

Shared AI environment:

```text
PROJECT_AI_PROVIDER=openai | openai_compatible | deterministic
PROJECT_AI_API_KEY=...
PROJECT_AI_BASE_URL=https://...       # optional; Responses-compatible endpoint
PROJECT_AI_MODEL=...
```

`PROJECT_18_AI_PROVIDER` and `OPENAI_API_KEY` remain compatibility fallbacks.

Optional shared reliability configuration:

```text
PROJECT_REDIS_URL=redis://localhost:6379/0
PROJECT_CELERY_BROKER_URL=            # optional; defaults to PROJECT_REDIS_URL
```

Install optional integrations as needed:

```bash
uv sync --project ai_provider_gateway --extra openai
uv sync --project ai_provider_gateway --extra redis
uv sync --project ai_provider_gateway --extra celery
```

## Reliability semantics

### Provider dispatch

- The primary provider is attempted first, followed by configured alternates.
- Known provider and transport failures can proceed to an alternate provider and then the consumer's local fallback.
- Unexpected programming errors and provider configuration errors propagate. They are not silently reported as ordinary provider failures.
- Transient network failures are retried with bounded linear backoff.
- Cache read/write backend failures are logged and bypassed; they do not discard a successful provider result.
- Redis rate/quota backend failures are fail-closed: a configured shared enforcement boundary is not silently replaced with per-process counters.

### Rate limits and quotas

- Without Redis, rate limits and usage counters are process-local and suitable only for single-process development/testing.
- With Redis, rate increments are atomic and shared by workers. The Redis implementation uses a fixed-duration window; it is not a true rolling sliding window.
- Each HTTP rate-limit policy must use a distinct `policy_name`; Redis counters use separate namespaced keys and atomically initialize their expiry.
- Redis quota accounting is shared and supports an optional atomic hard limit through `CapabilityRequest.quota_limit`.
- Quota counters are cumulative until explicitly reset. They do not currently implement daily/monthly billing periods; consumers must define and schedule any required reset/window policy.

### Idempotency

Use `claim(operation, key, owner_token)`, `complete(...)`, and `release(...)` rather than a separate get/execute/save sequence when concurrent duplicate execution matters.

- Redis claims use atomic `SET NX EX`; completion and release verify ownership atomically.
- The default claim TTL is 24 hours. Set a TTL longer than the maximum expected operation duration.
- An expired claim can be acquired again after a worker crash. This is a recovery mechanism, not an exactly-once guarantee for external side effects.
- A crash after a provider performs an operation but before the result is committed can still require consumer-side reconciliation or an outbox/operation-status strategy.
- The in-memory store is atomic only inside one process and is not durable.

### Celery

The gateway publishes named tasks and serializable payloads. Consuming applications register task handlers, configure routing, run workers, and own task retry/acknowledgement policy. The gateway does not register product-specific task handlers.

## Tests

From the workspace root:

```bash
uv sync --project ai_provider_gateway --extra redis --extra celery --dev
PYTHONPATH=. uv run --project ai_provider_gateway python -m pytest -q ai_provider_gateway/tests
```

The CI workflow runs unit/contract tests and real Redis/Celery broker integration tests using a Redis service. Live paid-provider requests are not part of routine CI; verify those in a controlled environment with test credentials and explicit cost limits.

## Production readiness

Passing local and CI tests is not by itself a production-readiness certification. Each consuming deployment must verify its provider endpoint and credentials, Redis availability/fail-closed behavior, worker registration and lifecycle, quota period policy, consumer authorization, and recovery from partial external operations.
