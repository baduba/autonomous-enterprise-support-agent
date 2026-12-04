# Sliplane deployment plan (not provisioned)

Status: **plan only.** Nothing has been created, no credential exists in this
repository, and provisioning requires an explicit human decision because it creates
**paid resources**.

Prices below are the public list prices from the Sliplane pricing page (Germany
region, **VAT excluded**, read in December 2026). They are the platform's numbers,
not measurements of this workload.

## The stack that has to run

| Component | Kind | Public | Why it exists |
|---|---|---|---|
| `web` | App runtime (Next.js) | **yes** | the only user-facing surface |
| `api` | App runtime (FastAPI) | yes (for SSE + CORS) | REST + SSE, auth, approvals, audit |
| `worker` | App runtime | no | consumes queued runs |
| `sandbox` | App runtime | no | simulated enterprise systems, internal token only |
| `redis` | 1-click preset | no | run queue, event bus, replays |
| `postgres` | **managed** Postgres | no | durable state + hash-chained audit |

Optional for a reviewer-facing demo: Prometheus + Grafana + Tempo + OTel collector
(the `observability` profile).

## Cost options

| Tier | Servers | Managed PG | Monthly (excl. VAT) | What you get |
|---|---|---|---|---|
| **Minimal** | 1 × Base (2 vCPU / 2 GB, €17.80) | PG Starter (1 vCPU / 1 GB, €19.00) | **€36.80** | Fits web+api+worker+sandbox+redis only with tight memory; expect swaps under any concurrency. Demo-only, cold-start risk. |
| **Recommended demo** | 1 × Large (4 vCPU / 8 GB, €45.00) | PG Base (1 vCPU / 2 GB, €24.70) | **€69.70** | Comfortable for 10–25 concurrent sessions (the measured envelope), observability off. |
| **Demo + observability** | Large (€45.00) + Medium (3 vCPU / 4 GB, €28.80) | PG Base (€24.70) | **€98.50** | Second server runs sandbox + redis + Prometheus/Grafana/Tempo so traces and dashboards are live during the interview. |
| **Small production-ish** | 2 × X-Large (8 vCPU / 16 GB, €88.20 each) | PG Medium (2 vCPU / 4 GB, €45.00) | **€221.40** | N api replicas + N worker replicas, still a single Postgres and no HA. |

Notes that change the arithmetic:

- Sliplane bills **per server**, and services on one server are free, so packing
  services is the lever. RAM, not vCPU, is the binding constraint here (Next.js +
  uvicorn + worker + sandbox ≈ 1.6–2.2 GB at rest, more under load).
- Storage: 20 GB per server and 10 GB per Postgres are included; AESA's data is
  small (synthetic), so no extra block storage is needed for a demo.
- Egress is free on the app runtime and on Postgres, so there is no traffic trap.
- Managed Postgres advertises **100 max connections**; the API pool is 10 + 20
  overflow **per process**, so more than ~3 API replicas would need a smaller pool
  or PgBouncer even on the biggest plan.
- Excluded: a domain (Sliplane subdomains and SSL are free), the LLM console
  subscription (not billed per token here), and the engineer's time.

## Target architecture

```mermaid
flowchart TB
  U["Browser / reviewer"] -->|HTTPS + SSE| WEB["web (public)"]
  WEB -->|REST + SSE| API["api (public)"]
  API --> RD[("redis (internal)")]
  WK["worker (internal)"] --> RD
  API --> PG[("managed Postgres")]
  WK --> PG
  WK --> SB["sandbox (internal)"]
  API --> SB
  subgraph s2["optional second server"]
    SB
    OBS["prometheus + grafana + tempo + otel"]
  end
```

## Provisioning steps (when authorised)

1. Create a **new isolated project** `aesa` — never reuse an existing project.
2. Add **Managed PostgreSQL** (PG Base), record the connection string as a secret,
   run `CREATE EXTENSION IF NOT EXISTS vector;` only if
   `AESA_SEARCH_BACKEND=pgvector`.
3. Add **Redis** from the preset; keep it internal.
4. Deploy `sandbox` from `infrastructure/docker/sandbox.Dockerfile`; internal only;
   secrets: `AESA_SANDBOX_SERVICE_TOKEN`.
5. Deploy `api` from `infrastructure/docker/api.Dockerfile`; set
   `AESA_JWT_SECRET` (generated, not defaulted), `AESA_DATABASE_URL`,
   `AESA_REDIS_URL`, `AESA_SANDBOX_BASE_URL=http://sandbox:8081`,
   `AESA_RUN_DISPATCH=queue`, `AESA_CORS_ORIGINS=https://<web-domain>`.
6. Deploy `worker` from `infrastructure/docker/worker.Dockerfile` with
   `AESA_RUN_DISPATCH=queue`, `AESA_WORKER_CONCURRENCY=8`, internal only.
7. Deploy `web` from `apps/web/Dockerfile` with build arg
   `NEXT_PUBLIC_API_BASE_URL=https://<api-domain>/api/v1`; attach the domain here.
8. Seed the demo data once: `python -m aesa_api.seed_cli` (or let the API seed on
   boot with `AESA_DEMO_MODE=true`).
9. Verify: `GET /readyz` → 200, `GET /audit/verify` → `valid: true`, run scenario A
   from the `/demo` page, then `POST /admin/demo/reset` to leave it clean.

Estimated hands-on time: 45–75 minutes for steps 1–9, mostly image builds.

## What the demo tier cannot do (be explicit in the interview)

- **No HA.** One server per role; if it restarts, SSE streams drop (clients
  reconnect with `Last-Event-ID`) and in-flight runs resume from their checkpoint
  via the queue.
- **Single Postgres.** Backups are managed; failover is not.
- **Not the 4,000-session target.** The measured envelope is 10 concurrent sessions
  on this class of hardware ([benchmarks/RESULTS.md](../benchmarks/RESULTS.md)).
  Beyond that, the structural fixes listed in [scalability.md](scalability.md)
  (audit chain partitioning, pooler, Redis-backed SSE ring and rate limiter) come
  first.
- **Cold LLM latency.** With the real console provider, each decision costs seconds;
  the demo page shows real numbers, so long turns are a feature of the measurement,
  not a bug.

## Cost control if it stays up

- `AESA_BUDGET_TENANT_USD_MONTH` and `AESA_SESSION_TOKEN_QUOTA` bound model spend.
- The rate limiter (120 req/min per principal) bounds accidental load.
- Sliplane bills per server, so a demo left running costs the same whether it is
  used or idle; the honest answer for a portfolio is to provision for the interview
  window and tear down afterwards.
