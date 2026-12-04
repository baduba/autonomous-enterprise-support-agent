# Scalability

This document separates three things that are easy to conflate:

1. what has been **measured** (see [benchmarks/RESULTS.md](../benchmarks/RESULTS.md));
2. what the measured numbers **imply** about capacity;
3. what must **change** before the 4,000-concurrent-session target in the brief.

## Measured baseline

| Metric | Measured at 10 VUs | Notes |
|---|---|---|
| Concurrent workflows | 10 | `AESA_RUN_DISPATCH=queue`, 1 worker, `AESA_WORKER_CONCURRENCY=8` |
| Completed workflows/s | ~2.4 | 286 conversations in 120 s |
| HTTP req/s | ~9.0 | each conversation = 1 session + 1 message + ~3 polls |
| API latency p95 / p99 | 33 ms / 54 ms | read path while workflows run |
| Run latency p95 | ~1.5 s | simulated provider, includes 500 ms poll granularity |
| Error rate | 0% | after the three defects in [bugs.md](bugs.md) were fixed |
| Failed runs | 0 of 286 | 5.9% paused correctly for approval |

Host: 12 shared vCPU, 31 GiB RAM, load generator on the same machine. A real
capacity test uses a dedicated generator and a quiet host, so treat these as a
floor, not a ceiling.

## Per-unit cost model

Numbers below are the *shape* of the system, and they are what a capacity plan is
built from:

| Resource | Per concurrent run | Basis |
|---|---|---|
| Workflow memory | ~10–25 MB | 12-state graph, one checkpoint document, one sandbox client |
| DB connections | 1 active + short-lived ones per helper session | pool 10 + 20 overflow **per process** |
| Audit writes | 3–6 per run | append-only chain, serialised per tenant |
| Redis | 1 stream + 500-event ring per run | replay buffer is in-process today |
| Sandbox calls | 2–5 per run | diagnosis + mutation + verification read |

## What the target implies

4,000 concurrent sessions at ~2.4 workflows/s per worker core would need roughly
`4,000 / 8` ≈ 500 worker concurrency slots (each run holds one slot for ~1 s in
simulated mode, far longer with a real model). With a real model at 3–8 s per
decision and 3 decisions per run:

- 4,000 concurrent sessions ≈ 4,000 in-flight workflows;
- at 50 MB per workflow (real model context, larger state) that is ~200 GB of RAM
  spread across replicas — feasible with 20–40 worker pods of 8 slots each;
- the binding constraint is **not** CPU: it is the audit chain (single writer per
  tenant) and the database connection budget.

## Structural bottlenecks (in the order they bite)

1. **Audit chain serialisation per tenant.**
   The chain must stay gapless and hash-linked, so appends for one tenant are
   serialised (Postgres advisory lock, or an in-process lock on SQLite). At
   ~10³ appends/s for a single tenant this becomes the ceiling.
   *Fix:* partition the chain (per tenant + period, or per entity) and keep a
   verifier that walks the partitions in order. This is a schema change, not a
   performance tweak, and it is the first thing to do before a real load test.
2. **Postgres connections.** 30 per process × N replicas must stay under
   `max_connections`. *Fix:* PgBouncer in transaction pooling mode, and a smaller
   per-process pool once a pooler is in front.
3. **In-process SSE ring buffer.** Replay only works if the same process serves the
   reconnect. *Fix:* move the buffer to Redis streams (the interface is already
   `_emit`/`Last-Event-ID`, so this is a swap behind `EventBus`).
4. **Single worker replica.** Throughput scales linearly with worker replicas
   because the claim is an atomic `UPDATE ... RETURNING`; that path is already
   safe with N workers (proven by the atomic-claim test).
5. **Rate limiter is per process.** With N API replicas a per-principal limit
   becomes N × 120. *Fix:* back the limiter with Redis, same interface.

## Scaling path

```mermaid
flowchart TB
  LB["L7 load balancer (sticky-free)"]
  subgraph api["api replicas xN"]
    A1[api]
    A2[api]
  end
  subgraph work["worker replicas xM"]
    K1["worker (8 slots)"]
    K2["worker (8 slots)"]
  end
  PG[("Postgres primary")]
  PGB["PgBouncer"]
  RD[("Redis: queue + SSE streams + rate limit")]
  SB["sandbox (stateful)"]
  T["Tempo / Prometheus (shared)"]

  LB --> A1
  LB --> A2
  A1 --> PGB --> PG
  A2 --> PGB
  A1 --> RD
  K1 --> RD
  K2 --> RD
  K1 --> PGB
  K2 --> PGB
  K1 --> SB
  K2 --> SB
  A1 --> T
  K1 --> T
```

Every tier is stateless except Postgres, Redis and the sandbox, so horizontal
scaling is "add replicas" — after the four structural items above.

## Distributed observability

```mermaid
flowchart LR
  A["api / worker"] -- OTLP gRPC --> OC["otel-collector"]
  OC -- traces --> T["Tempo"]
  OC -- metrics --> P["Prometheus"]
  P --> G["Grafana"]
  A -- "/metrics scrape" --> P
  G -- "trace_id → search" --> T
```

`trace_id` is recorded on the run and copied into the incident, so a support
engineer can go from a ticket to the exact trace without guessing timestamps.

## What is deliberately not claimed

- No 4,000-VU number. This workstation is shared; the authorised ceiling for real
  load was 10 VUs, and inventing the rest would be misleading.
- No autoscaling policy. The metrics needed (`aesa_queue_depth`,
  `aesa_worker_active_runs`, `aesa_concurrent_sessions`) exist, but a policy is
  only meaningful against a real production baseline.
