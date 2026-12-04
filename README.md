# AESA — Autonomous Enterprise Support Agent

Autonomous T0/T1/T2 enterprise support: an agent that investigates, acts on sandbox
corporate systems, verifies the outcome and escalates when the evidence or the
policy says so. Built as a portfolio-grade reference implementation, not a chatbot demo.

> All data is synthetic. Nothing in this repository touches real infrastructure.

## What this repository demonstrates

| Capability | Where |
|---|---|
| Deterministic policy engine (LLM is never the security authority) | `services/agent/aesa_agent/policy` |
| 12-state agent workflow with checkpoints and resume | `services/agent/aesa_agent/workflow` |
| 16 tools over simulated corporate APIs with real state changes | `services/agent/aesa_agent/tools`, `services/sandbox` |
| Hybrid RAG with per-document ACL and evidence sufficiency checks | `services/agent/aesa_agent/rag` |
| Human-in-the-loop approvals bound to action + target + expiry | `services/api/aesa_api/routes/approvals.py` |
| Append-only hash-chained audit trail with tamper detection | `services/core/aesa_core/audit.py` |
| Multi-tenant isolation and RBAC enforced on every tool | `services/core/aesa_core/security.py` |
| SSE execution timeline (state, agent, tools, policy, latency, cost, trace) | `apps/web/src/app/(app)/agent`, `services/api/aesa_api/routes/runs.py` |
| OpenTelemetry traces, Prometheus metrics, provisioned Grafana dashboards | `observability/` |
| FinOps: roteamento, orçamentos, cache, circuit breaker, custo real vs projetado; auditoria de tokens por etapa | `services/agent/aesa_agent/providers/router.py`, [docs/auditoria-de-tokens.md](docs/auditoria-de-tokens.md) |
| 108 testes + dataset de 84 casos (simulado e real separados) + harness documentado | `tests/`, `evaluations/`, [docs/harness.md](docs/harness.md) |
| Demo de entrevista em um clique (conversa, workflow, ferramentas, política, evidência, aprovação, custo) | `apps/web/src/app/(app)/demo` |
| Scripts k6, capacidade medida e gargalos documentados | `benchmarks/`, [docs/scalability.md](docs/scalability.md) |
| Catálogo de bugs (27) e aprendizados: o que quebrou e o invariante que corrigiu | [docs/bugs.md](docs/bugs.md), [docs/aprendizados-e-boas-praticas.md](docs/aprendizados-e-boas-praticas.md) |

## Quick start

```bash
cp .env.example .env   # set AESA_JWT_SECRET / AESA_SANDBOX_SERVICE_TOKEN (any random string works locally)
make install           # uv venv + python deps + npm ci
make up                # postgres, redis, sandbox, api, worker, web
open http://localhost:3000
```

`make up` seeds demo users, synthetic corporate data and the knowledge base on first start.
For observability add `make up-observability` (Grafana on :3001).

Without Docker (three terminals, API on :8080, sandbox on :8081):

```bash
make dev-sandbox
make dev-api-only
make dev-web
```

Ports are remappable when something already occupies 3000/8080 — set `AESA_API_PORT`,
`AESA_WEB_PORT`, `AESA_PUBLIC_API_URL` and `AESA_CORS_ORIGINS` together; see
[docs/deployment.md](docs/deployment.md#port-collisions).

Demo credentials are printed by `make seed` and documented in [docs/demo.md](docs/demo.md).

## Architecture

```
Browser ──SSE──> API (FastAPI) ──> Orchestrator (LangGraph)
                    │                    │
                    │                    ├──> Policy engine (deterministic)
                    │                    ├──> LLM router (simulated | litellm | cli)
                    │                    ├──> Tool layer ──> Sandbox APIs
                    │                    └──> Retrieval (hybrid, ACL-aware)
                    └──> Postgres (state, audit, finops) + Redis (events, cache)
```

See [docs/architecture.md](docs/architecture.md) for the full picture and
[docs/adr](docs/adr) for the decision records.

## What has actually been verified

These are measured in this repository, reproducible with `make test` and `make eval`:

| Check | Result | How to reproduce |
|---|---|---|
| Python test suite | **108 passing** (unit, integration, contract, e2e, security, recovery) | `pytest tests -q` |
| Agent evaluation, simulated provider | **84/84 cases**, 0 forbidden-tool violations | `make eval` |
| Agent evaluation, real LLM | **24 cases: 23 passed, 0 forbidden executions, 1 tool-selection miss** — [evaluations/RESULTS.md](evaluations/RESULTS.md) | `python -m evaluations.runner --mode real` |
| Scenario A–F end to end | passing in tests, in the Docker stack and on the `/demo` page | `pytest tests/e2e` / `make up` |
| Audit chain integrity | verified; tampering, deletion and reorder detected | `GET /api/v1/audit/verify` |
| Load capacity (measured) | **10 concurrent sessions, ~2.4 workflows/s, p95 33 ms, 0 errors** | [benchmarks/RESULTS.md](benchmarks/RESULTS.md) |
| Failure/recovery drills | 13 tests covering duplicate and expired approvals, tool timeout, Redis and DB outages, SSE disconnect, atomic claim | `pytest tests/recovery` |

Evaluation reports: [evaluations/report-simulated.json](evaluations/report-simulated.json),
[evaluations/report-real-adversarial.json](evaluations/report-real-adversarial.json),
[evaluations/report-real-sample12.json](evaluations/report-real-sample12.json).

Simulated and real results are **never averaged**: the simulated provider is a
deterministic test double, the real one is a console LLM. The comparison and the
overfitting caveat are in [evaluations/RESULTS.md](evaluations/RESULTS.md).

## Honesty rules

- Every metric shown in the UI is either labelled **real** (collected by this app),
  **synthetic** (seed data) or **projection** (documented assumption).
- No benchmark number is published without a reproducible script and recorded setup.
- The 4,000-concurrent-session target from the brief is **not** claimed: the measured
  envelope is 10, and the path beyond it is documented, not simulated.
- The simulated LLM is always labelled. Real providers are opt-in and budget-capped.

## Repository layout

```
apps/web                  Next.js 16 UI (PT/EN, dark/light)
services/api              FastAPI: auth, sessions, SSE, approvals, audit, metrics
services/agent            Workflow (LangGraph), policy engine, tools, RAG, providers
services/sandbox          Simulated identity, desk, monitoring, infra, assets, KB
services/worker           Queue consumer for AESA_RUN_DISPATCH=queue
services/core             Config, DB, audit chain, security, telemetry, FinOps, search
packages/contracts        OpenAPI snapshots of both services
observability             Prometheus rules, Grafana dashboard, OTel collector, Tempo
tests                     unit · integration · contract · e2e · security
evaluations               72-case dataset, runner and last report
benchmarks                k6 scripts, results log (no fabricated numbers)
docs                      architecture, ADRs, threat model, security review, bugs, runbooks, demo, interview
infrastructure            Dockerfiles and Sliplane notes
```

## License

Apache-2.0.
