# Architecture

## Goals

1. An agent that **acts** on corporate systems and **proves** the result, not a chat UI over fixtures.
2. Security that does not depend on the model: policy is deterministic and evaluated outside the LLM.
3. Every claim in the UI is traceable to a record: run step, tool call, policy rule, audit hash, token count.

## Context

```mermaid
flowchart LR
  subgraph client[Client]
    B[Browser]
  end
  subgraph edge[Edge]
    W["web (Next.js 16)"]
  end
  subgraph core[Core platform]
    A["api (FastAPI)"]
    K["worker (run consumer)"]
    O["orchestrator (LangGraph)"]
  end
  subgraph state[State]
    PG[(Postgres)]
    RD[(Redis)]
  end
  subgraph ext[Simulated enterprise systems]
    SB["sandbox: identity, desk, monitoring, infra, KB, assets"]
  end
  subgraph llm[Model providers]
    SIM[simulated]
    CLI["cli console (real)"]
    LIT[litellm / hosted]
  end

  B -- HTTPS --> W
  B -- "SSE /api/v1/runs/{id}/events" --> A
  W -- REST --> A
  A -- enqueue --> RD
  K -- claim --> RD
  A --> O
  K --> O
  O --> PG
  O --> RD
  O -- "tenant + service token" --> SB
  O -- router --> SIM
  O --> CLI
  O --> LIT
```

`AESA_RUN_DISPATCH=inline` executes the workflow inside the API process (default for
local demo); `queue` moves it to the worker, which is the multi-replica path.

## Request lifecycle

```mermaid
sequenceDiagram
  autonumber
  participant U as User (browser)
  participant API as api
  participant DB as Postgres
  participant OR as orchestrator
  participant SB as sandbox
  participant LLM as provider

  U->>API: POST /sessions/{id}/messages
  API->>DB: persist message + run (queued)
  API-->>U: 202 {run_id}
  API->>OR: start_run (inline) or worker claims (queue)
  OR->>LLM: classify / decide (with tool schemas)
  LLM-->>OR: intent + tool + args
  OR->>OR: policy.evaluate (deterministic)
  alt needs approval
    OR->>DB: approval(pending), run=awaiting_approval
    OR-->>U: SSE event approval.required
    U->>API: POST /approvals/{id}/decision (guarded UPDATE)
    API->>OR: resume_run
  end
  OR->>SB: tool call (idempotency key)
  SB-->>OR: result
  OR->>SB: re-read state (verification)
  OR->>DB: resolve + audit chain append
  OR-->>U: SSE step.completed / run.completed
```

## Services

| Service | Responsibility | Stateless |
|---|---|---|
| `apps/web` | Operations Center, Live Agent (SSE), Incidents, Governance, Observability | yes |
| `services/api` | Auth, sessions, SSE stream, approvals, audit, metrics, admin | yes (state in Postgres/Redis) |
| `services/agent` | Workflow, policy, tools, RAG, providers, verification | yes |
| `services/sandbox` | Simulated corporate systems with real state and authorization | yes (SQLite/Postgres) |
| `services/worker` | Consumes queued runs when `AESA_RUN_DISPATCH=queue` | yes |
| `services/core` | Config, DB, audit chain, security, telemetry, FinOps, search | library |
| `packages/contracts` | Shared JSON schemas and the published OpenAPI snapshot | n/a |

## The 12-state workflow

`authenticate → classify_intent → assess_severity → retrieve_knowledge → investigate →
select_action → evaluate_policy → request_approval → execute_tool → verify_outcome →
resolve_or_escalate → audit_and_report`

Design notes:

- **Checkpoints**: `workflow_runs.state` holds the JSON checkpoint; each step is persisted
  before the next one runs, so a run can be inspected (and, for approval pauses, resumed) later.
- **Approval pause**: `request_approval` ends the graph invocation with `awaiting_approval`.
  `resume_run` continues from `execute_tool`, never from the start.
- **Bounded retry**: a failed verification retries the action **once**, and never for
  high-risk tools — those escalate instead.
- **Terminal status is written last**: a run is only `completed` after the audit entry is
  durable, so consumers can trust the terminal state.
- **Idempotency**: tool handlers derive a stable key from `(run, tool, args)` and send it to
  the sandbox; a retry cannot execute the same mutation twice.

## Division of responsibility

| Concern | Owner | Why |
|---|---|---|
| Intent, severity, plan | LLM (or simulated provider) | Language understanding |
| Allowed tool, allowed role, approval need | **Policy engine** | The model must not be the security authority |
| Slot validation | Pydantic at the tool boundary | Fail closed on malformed args |
| Authorization at the target system | Sandbox (re-checks role/tenant) | Defense in depth |
| Did the action work? | Verification (re-reads state) | Trust evidence, not the model |
| History | Hash-chained audit | Detect tampering |

## Retrieval

- Chunking: sentence/paragraph aware, configurable size and overlap.
- Embeddings: deterministic hashed bag-of-words by default (hermetic, no API calls); the
  `EmbeddingProvider` seam allows a hosted model.
- Hybrid score: `0.55 * BM25 + 0.45 * cosine`, one chunk per document (diversity), ACL
  filtered per caller role.
- Evidence sufficiency: top score below threshold ⇒ the agent says it lacks evidence
  instead of inventing an answer.

## Approval pause and resume

```mermaid
stateDiagram-v2
  [*] --> running: message accepted
  running --> awaiting_approval: policy = require_approval
  awaiting_approval --> running: decision approved (guarded UPDATE wins once)
  awaiting_approval --> escalated: decision rejected
  awaiting_approval --> escalated: approval expired before the decision
  awaiting_approval --> awaiting_approval: second concurrent decision (409)
  running --> awaiting_user: agent needs information
  running --> completed: verification passed
  running --> escalated: verification failed twice
  running --> blocked: policy deny / injection
  running --> failed: workflow error (recorded with a reason)
  completed --> [*]
  escalated --> [*]
  blocked --> [*]
  failed --> [*]
```

Only the request that flips the approval from `pending` to a final state resumes the
run: the route performs a guarded `UPDATE ... WHERE status='pending'` and returns 409 to
the loser, so a double click cannot execute a mutation twice.

## Scaling model

- APIs async, state externalised in Postgres/Redis, event bus per run.
- Backpressure: bounded queues, per-principal rate limiting (120 req/min default),
  concurrency limits per model, `AESA_WORKER_CONCURRENCY` per worker.
- Streaming: SSE with `Last-Event-ID` replay (500-event ring buffer per run); the socket
  closes on paused runs so an approval wait does not burn a connection.
- Schema evolution: additive reconciliation on boot (`aesa_core.schema`), so an upgraded
  image repairs an older database instead of failing at the first insert.
- The 4,000 session target is a goal; `benchmarks/RESULTS.md` records what has actually
  been measured (10 concurrent sessions proven) and `docs/scalability.md` derives what
  must change before the target is reachable.

## Known limitations

- The simulated provider is keyword-driven; it is a test double, not a reasoning model.
- The hashed embedding is adequate for the synthetic corpus and not competitive with a real
  embedding model on open-domain retrieval.
- SSE replay uses a 500-event ring buffer per run.
- SQLite is used for the sandbox locally; Postgres is the production path.
- Approval decisions are single-approver (one named human), with segregation of duties
  enforced (the requester cannot approve their own action).
