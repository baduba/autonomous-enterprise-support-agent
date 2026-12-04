# AESA — Executive Summary (English)

## What it is

AESA (Autonomous Enterprise Support Agent) is a portfolio-grade reference
implementation of an **enterprise support agent that actually acts** — it
authenticates the user, classifies the request, retrieves governed knowledge,
investigates live systems, evaluates a deterministic policy, obtains human
approval when required, executes the mutation once, and writes a tamper-evident
audit trail.

The interesting engineering is not the prompt. It is everything that makes
"acting" safe and affordable: idempotent mutations, crash recovery that never
repeats a side effect, atomic budget reservation across replicas, and
observability that tells you which component is the bottleneck.

## Scope delivered

| Area | Status |
| --- | --- |
| Agent workflow (9 nodes, persisted state) | Delivered, tested |
| Deterministic policy engine (allow / approve / deny) | Delivered, tested |
| Sandboxed tools with idempotency keys | Delivered, tested |
| Hybrid retrieval (lexical + vector) | Delivered, evaluated |
| Hash-chained audit trail (per-tenant serialized) | Delivered, tested |
| Distributed coordination (Redis): rate limit, budget, lease/fencing, DLQ | Delivered, tested against real Redis |
| AI governance & FinOps (daily/monthly budgets, alerts, kill switch, admin API) | Delivered, tested |
| Observability (executive / engineering / AI-FinOps dashboards, OTel + Tempo) | Delivered, validated with real data |
| Failure Lab (per-tenant fault injection, demo-only) | Delivered, tested |
| Resilience drills (real container kills) | 8 scenarios executed |
| Prompt/token optimization | Measured: −54.2% prompt chars, −26.5% calls, 84/84 quality |
| Load tests | Executed up to 50 VUs (authorized ceiling) |
| Paid providers / cloud provisioning | **Not done — intentionally blocked** |

## Numbers I stand behind

- **84/84** evaluation cases preserved while cutting prompt characters by **54.2%**
  and LLM calls by **26.5%** (`evaluations/RESULTS.md`).
- **+27% throughput / −37% run p95** going from 1 to 2 worker processes — real but
  **sublinear**, measured, not projected (`benchmarks/RESULTS.md`).
- **Atomic budget reservation verified across two replicas**: 10 reservations of
  $0.10 against a $0.50 cap → exactly 5 approved
  (`tests/integration/test_distributed_real_redis.py`).
- **No duplicate mutation** when the worker dies between the mutation and the
  confirmation: the sandbox `restart_count` delta is 1
  (`tests/recovery/test_crash_after_mutation.py`).
- **166 automated tests**, 10 skipped (real-infra tests need Redis/PostgreSQL).

## Numbers I explicitly do **not** claim

- Dollar savings. The console I had access to reports token counts that are **not**
  a function of prompt size (1,998 chars → 14,284 tokens; 21,498 → 6,516). Claiming
  token savings from character counts would be fabrication.
- "4,000 sessions = 4,000 concurrent workflows." Measured behaviour and arithmetic
  show 4,000 users at 1–5% activity means **single-digit to low double-digit**
  concurrent workflows; 4,000 simultaneous inferences is a provider-TPM problem
  before it is a CPU problem (`docs/capacity-4000.md`).
- Production readiness. The CI being green proves what exists works; it says
  nothing about what is missing — see `docs/fase-3-status.md` for the item-by-item
  traceability matrix with five explicit classifications.

## Design decisions worth discussing

1. **Policy is deterministic and outside the model.** No LLM output can authorize a
   mutation by itself.
2. **Intent is persisted before the side effect.** Recovery replays the persisted
   intent instead of asking the model again, so the idempotency key never changes
   between attempts.
3. **Budget is reserved atomically in Lua, before inference.** Check-then-act across
   replicas is a race; a single critical section is not.
4. **Unknown cost is recorded as unknown**, never silently refunded.
5. **Evidence is labelled.** Every number in the docs is measured, derived,
   estimated, simulated or projected — and says which.

## Deliberate limitations

- No paid LLM provider and no cloud provisioning were authorized, so real-provider
  latency, `usage`-based cost accounting, TPM enforcement and cross-replica SSE
  balancing remain unvalidated.
- The public demo uses synthetic data, a simulated provider and restrictive limits,
  and the simulated provider is always identified as such.
