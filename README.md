# AI Provider Gateway

## Project State

- Backlog status: `Pending`
- Shared template: [PROJECT_README_TEMPLATE.md](../PROJECT_README_TEMPLATE.md)

## Purpose

AI-focused provider selection and capability dispatch for `project_rm`, with reusable reliability adapters.

## Interface Contract

- Interface adapter: `adapters/interface_adapter.py`
- Public operations: `provider_name`, `is_provider_ready`, `select_ai_provider`, `generate_campaign_creatives`, `build_provider_payload`, `classify_allowed_text`
- Shared AI provider behavior stays here; project-specific business rules stay in the consuming app

## What It Owns

- Provider selection and readiness checks.
- Shared AI copy generation patterns for marketing/ad projects.
- Reusable cache, idempotency, queue, retry, security, and observability helpers that support provider calls and can also be used independently.

## What It Does Not Own

- Project-specific business rules.
- Database persistence for individual apps.
- Authentication.
- Billing.

## Production backend decision

Local implementations are dependency-light for tests and laptop development.
Production deployments should use Redis for shared cache and idempotency, with
Celery backed by Redis for durable background jobs. Applications depend on the
public adapter contracts rather than importing Redis or Celery directly. This
keeps one mental map while allowing local fallbacks and multi-process hosting.

Required production environment variables:

- `PROJECT_REDIS_URL`
- `PROJECT_CELERY_BROKER_URL` (optional; defaults to `PROJECT_REDIS_URL`)

## Connection Rule

AI consumers should use this gateway for provider selection and capability dispatch. The reliability helpers are reusable boundaries; this project does not currently implement generic email, payment, or arbitrary HTTP provider integrations.

## Shared AI Configuration

Every new AI consumer uses this one environment contract:

```text
PROJECT_AI_PROVIDER=openai | openai_compatible | deterministic
PROJECT_AI_API_KEY=...
PROJECT_AI_BASE_URL=https://...       # optional; requires a Responses-compatible endpoint
PROJECT_AI_MODEL=...
```

`PROJECT_18_AI_PROVIDER` and `OPENAI_API_KEY` remain temporary backwards-
compatible fallbacks. One API key cannot work across unrelated AI vendors; the
portable boundary is an OpenAI-compatible endpoint plus this shared setting
shape. Product adapters retain their domain prompts, allowed outputs, and safe
fallback rules.

Install the `openai` extra in consumers that call `classify_allowed_text` with
`openai` or `openai_compatible` configured:

```bash
uv sync --project ai_provider_gateway --extra openai
```

The SDK remains optional for consumers that only use deterministic behavior or
the gateway's reliability adapters.

## Shared Architecture Contract

Follow the canonical [project architecture mental map](../PROJECT_ARCHITECTURE_MENTAL_MAP.md). Keep boundary, orchestration, core, adapter, feature-flow, and billing responsibilities aligned with it.

## Runtime Dependencies

`pyproject.toml` and `uv.lock` define the shared adapter environment. Pydantic
Settings validates the stable AI, Redis, Celery, and incident-response
configuration. HTTPX is used for external provider and incident webhook calls.
The FastAPI middleware hooks are optional integrations, so install the
`fastapi` extra only in API consumers. Install `redis` and `celery` extras for
the documented multi-process production cache/idempotency/worker setup; local
fallbacks keep tests and single-process development dependency-light. This
library has no API app, CLI, relational storage, password ownership, or
in-process recurring scheduler of its own, so FastAPI application, Typer,
SQLAlchemy/Alembic, PostgreSQL/SQLite, pwdlib, and APScheduler are not core
dependencies. Celery is justified here only when the consuming deployment
actually runs a broker and independent worker process.

## Marketing AI orchestration and quota controls

Specialized apps request optional capabilities through `application/director.py` or
`adapters/interface_adapter.request_ai_capability`; they provide their domain prompt, configured provider callable, and a
deterministic local fallback. SEO drafting now sends its optional provider
requests through the shared dispatcher; AdBot, Lead Finder, and Media Automation
expose the same opt-in adapter for capabilities that need a model. The gateway owns caching, bounded retries, rate limiting, usage counters, and fallback
to alternate provider callables before local behavior. Provider credentials stay
server-side. The built-in usage and rate counters are per process; use the
existing Redis service if a deployment needs shared enforcement across workers.

The follow-on integrations are recorded as deferred work in the project-wide
[Marketing AI Orchestration and Deferred Roadmap](../PROJECT_ARCHITECTURE_MENTAL_MAP.md#marketing-ai-orchestration-and-deferred-roadmap). No separate orchestrator or integration projects are planned now.


## Install and test in the reusable workspace

From the workspace root, install local/test dependencies with `uv sync --project ai_provider_gateway`. Optional AI SDK use requires `--extra openai`; Redis and Celery are separate extras. This is a library without a server/worker entry point. Run contract tests with `PYTHONPATH=. uv run --project ai_provider_gateway python -m pytest -q ai_provider_gateway/tests`.
