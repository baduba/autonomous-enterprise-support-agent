# Benchmark results

Every number below was produced by the command written next to it. Nothing here
is estimated; where a figure is a projection it says so explicitly.

## Machine and configuration

| Item | Value |
|---|---|
| Host | Linux workstation, **12 vCPU**, **31 GiB RAM**, shared with other workloads |
| Orchestration | Docker Compose (Postgres, Redis, sandbox, API, worker, web, Prometheus, Grafana, Tempo, OTel collector) |
| API | 1 uvicorn process, `AESA_RUN_DISPATCH=queue`, 1 worker container |
| Worker | `AESA_WORKER_CONCURRENCY=8` |
| DB pool | `pool_size=10`, `max_overflow=20` per process |
| LLM | `llm_mode=simulated` (deterministic double) — these numbers measure the **platform**, not a vendor model |
| Load generator | k6 on the same host (it competes for CPU; a real test uses a separate box) |
| Commit | `291b854` (post-fix queue run), `3f7285e` (inline + guardrail runs) |

Reproduce:

```bash
k6 run -e BASE_URL=http://localhost:8080/api/v1 -e STAGE=10 -e DURATION=2m \
  benchmarks/k6/load_mock_llm.js
```

## Measured runs

| # | Mode | Stage | Duration | Iterations | Requests | Req/s | Error rate | p50 | p95 | p99 | Run p95 | Completed | Paused |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | inline, limiter raised | 10 VUs | 2 m | 293 | 1,079 | 9.0 | 0.0% | 11.4 ms | 29.4 ms | 52.1 ms | 1,546 ms | 96.2% | 3.8% |
| 2 | inline, **default limiter** | 10 VUs | 60 s | 158 | 559 | 9.3 | 14.1% (all 429) | n/a | 27.7 ms | 52.2 ms | 1,051 ms | 96.9% | 3.1% |
| 3 | queue, **before fixes** | 10 VUs | 2 m | 305 | 1,083 | 9.0 | 0.0% | 13.0 ms | 29.0 ms | 45.1 ms | 1,047 ms | 74.8% | 11.5% |
| 4 | queue, **after fixes** | 10 VUs | 2 m | 286 | 1,084 | 9.0 | 0.0% | 11.6 ms | 32.6 ms | 54.0 ms | 1,544 ms | 94.1% | 5.9% |

- **Iterations** = complete support conversations (create session → send message →
  poll the run to a terminal state). **Run p95** is end-to-end workflow latency and
  includes the generator's 500 ms polling granularity, so it is an upper bound.
  **Paused** = runs correctly stopping at `awaiting_approval`.
- Rows 1–2: `AESA_RUN_DISPATCH=inline` (workflow executes inside the API).
- Rows 3–4: `AESA_RUN_DISPATCH=queue` with one worker.

## What each run measured

1. **Inline dispatch, limiter raised** — the platform itself: 10 concurrent
   workflows sustained 9 req/s and 2.4 workflows/s with 0 errors.
2. **Default rate limit (120 req/min per principal)** — the guardrail, not the
   platform, is the first ceiling: 79 of 559 requests were rejected with 429 and
   those iterations never started. This is intentional product behaviour, but any
   published figure has to state which limiter was in effect.
3. **Queue mode before the fixes** — this run *found* two production-grade bugs:
   the worker executed runs serially, and concurrent audit appends for the same
   tenant rolled back the caller's session, expiring ORM objects and failing
   13.8% of runs with `MissingGreenlet`. A third defect (schema drift) appeared
   immediately before it. All three are described in
   [docs/bugs.md](../docs/bugs.md) and covered by regression tests.
4. **Queue mode after the fixes** — 0 run failures, 0 HTTP errors, 94.1%
   completed, and the remaining 5.9% correctly paused for human approval.

## Proven capacity

At the authorised 10-VU ceiling, on 12 shared vCPU:

- **10 concurrent support sessions**, **~2.4 completed workflows/s**, **9 HTTP req/s**;
- API latency p95 ≈ 33 ms and p99 ≈ 54 ms while workflows run;
- zero HTTP errors and zero failed runs once the three defects were fixed.

## Why there is no 4,000-VU row

4,000 concurrent sessions is an **engineering target from the brief, not a
measured result**. This workstation is shared with other workloads, so the
authorised ceiling for real load was 10 VUs. Publishing a number for 4,000 would
be fabrication; instead:

- [docs/scalability.md](../docs/scalability.md) derives the *shape* of the curve
  from the measured per-run cost and states what must change before that target
  is reachable.
- The near-term limits are structural and already identified:
  1. **Audit chain serialisation per tenant** — appends are serialised to keep the
     hash chain gapless, so one tenant's chain has a single writer. That becomes
     the bottleneck long before the API does; partitioning the chain
     (per tenant + period) is the documented fix.
  2. **Postgres connections** — 30 per process; N API replicas × 30 must stay
     below `max_connections`, so a pooler (PgBouncer) is required.
  3. **Single-process API** — scale by replicas behind a load balancer, which
     requires moving the SSE ring buffer from process memory to Redis (it is
     in-process today).

## Interpretation for interviews

- The platform is not the latency source: with a deterministic model the whole
  workflow (auth → classify → policy → tool → verify → audit) finishes in ~1 s.
- The interesting engineering is what load *broke*, and that the failures were
  fixed with invariants (guarded UPDATE, savepoint, advisory lock, additive
  schema reconciliation) plus regression tests — not with retries and longer
  timeouts.
- The honest headline: **10 concurrent sessions proven, 2.4 workflows/s, 0 errors
  after fixes**; anything above that is a documented plan, not a result.
