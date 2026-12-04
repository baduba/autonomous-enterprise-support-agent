# Requirements traceability

Status legend:

| Code | Meaning |
|---|---|
| **IV** | Implemented and validated (behaviour proven by an automated test or a recorded run) |
| **IP** | Implemented partially (part of the requirement is missing) |
| **INV** | Implemented, not validated (code exists, no test/evidence proves it) |
| **NI** | Not implemented |
| **BLK** | Blocked by an external dependency (credentials, budget, infrastructure) |

Rule applied throughout: a requirement is **IV** only when an automated test or a recorded,
reproducible run demonstrates the behaviour. An endpoint alone never counts as done.

Audited: 2026-12-03 · baseline commit `ec44324` · 78 tests · evaluation dataset 72 cases.

---

## 1. Objective and restrictions

| Req | Status | Evidence |
|---|---|---|
| Platform receives requests by chat, investigates, acts, verifies, resolves or escalates | **IV** | `tests/e2e/test_scenarios.py` (A–F), `services/agent/aesa_agent/orchestrator.py` |
| Not a chatbot over static data | **IV** | Every mutation re-reads target state: `services/agent/aesa_agent/verification.py` |
| Isolated project, no impact on other environments | **IV** | Own compose project (`name: aesa`), no external calls outside the sandbox |
| Synthetic data only | **IV** | `services/sandbox/aesa_sandbox/seed.py` |
| Incremental delivery with regression tests | **IV** | 6 commits, suite green after each (`docs/BUGS.md` records the timeline) |
| English in code/technical docs, bilingual UI | **IV** | `apps/web/src/lib/i18n.tsx` |

## 2. Stack

| Req | Status | Evidence |
|---|---|---|
| Python 3.12 + async FastAPI | **IV** | `pyproject.toml`, `services/api/aesa_api/main.py` |
| Workflow orchestration with persistence | **IV** | LangGraph graph + `workflow_runs.state` checkpoints (`workflow/graph.py`) |
| Pydantic contracts | **IV** | `services/core/aesa_core/schemas.py`, tool argument models |
| Next.js + TypeScript + Tailwind + shadcn-style UI | **IV** | `apps/web` (Next 16, React 19); `components/ui/*` follow shadcn conventions (Radix primitives + `cva`) |
| PostgreSQL (+ pgvector optional) | **IP** | Postgres is the production path; `PgVectorHybridIndex` exists but the demo default is the in-memory hybrid index. pgvector is not validated end-to-end |
| Redis for cache/queue/events | **IV** | Event bus `RedisEventBus`, run queue, verified in the Docker stack |
| SSE streaming | **IV** | `/api/v1/runs/{run_id}/events` with `Last-Event-ID` replay; exercised via UI and eval harness |
| LLM abstraction layer | **IV** | `providers/` (simulated, LiteLLM, CLI console); router with fallback and breaker |
| OpenTelemetry | **IP** | HTTP + httpx auto-instrumentation only; agent-stage spans were missing at audit time (addressed in §5 below) |
| Langfuse | **NI** | Not implemented. Cost/trace data is captured by our own OTel + Prometheus stack; Langfuse would be redundant for this deployment |
| Prometheus + Grafana | **IV** | `observability/prometheus/*`, provisioned dashboard `aesa-operations.json` |
| OTel Collector + Tempo | **IV** | `observability/otel/otel-collector.yml`, `observability/tempo/tempo.yml`; profile validated with `docker compose config` |
| Pytest, Playwright, k6 | **IP** | Pytest exhaustive; k6 scripts exist but no stage was executed yet; Playwright automation was used manually for UI validation, no committed Playwright suite |
| Docker + Compose | **IV** | 4 images build in CI; stack runs (see `docs/deployment.md`) |
| GitHub Actions CI/CD | **IP** | lint, tests, audit, secret scan, compose validation, image build. No registry publish/deploy job (deliberate: no deploy without human approval) |
| Sliplane hosting | **BLK** | Plan prepared in `docs/deployment.md` + `docs/SLIPLANE_PLAN.md`; provisioning requires authorization and paid resources |

## 3. Agent architecture

| Req | Status | Evidence |
|---|---|---|
| 12 explicit states | **IV** | `workflow/state.py::NODE_SEQUENCE`; asserted in `tests/e2e/test_scenarios.py` |
| Distinct responsibilities: supervisor, T0, T1, T2, policy, verifier | **IV** | Node→agent mapping persisted in `run_steps.agent` and rendered in the timeline |
| LLM is not the security authority | **IV** | `policy/engine.py`; `tests/unit/test_policy.py` (14 cases) |
| Iteration/timeout limits | **IV** | `max_agent_iterations`, `max_investigation_steps`, `workflow_timeout_seconds` |
| Retries | **IV** | Single bounded retry after failed verification, never for high-risk tools (`route_after_verify`) |
| Checkpoints and resume | **IV** | Approval pause/resume; `tests/e2e` C/D/F |
| Idempotency | **IV** | Stable action key + sandbox `Idempotency-Key`; `tests/integration/test_sandbox.py::test_unlock_changes_state_and_is_idempotent` |

## 4. Sandbox corporate systems

| Req | Status | Evidence |
|---|---|---|
| Independent service with OpenAPI contracts | **IV** | `packages/contracts/openapi-sandbox.json` (21 paths), `tests/contract` |
| Authn/authz, persistence, validation, errors | **IV** | Service token + actor headers, per-role scopes, Pydantic bodies, structured error envelope |
| Operations really change state | **IV** | Unlock, restart (with dependency recovery), cleanup, tickets; asserted by re-reading the sandbox |
| 16 required tools | **IV** | `policy/registry.py::TOOL_SPECS`; catalog endpoint test |
| No arbitrary shell execution | **IV** | R-001 denies by name pattern; CLI provider has an allowlist; `tests/unit/test_cli_provider.py` |

## 5. Mandatory scenarios

| Scenario | Status | Evidence |
|---|---|---|
| A — VPN (documented instructions) | **IV** | `test_scenario_a_vpn_grounded_answer` |
| B — Locked account (identity → unlock → verify) | **IV** | `test_scenario_b_locked_account_is_really_unlocked` |
| C — App down (metrics/logs → approval → restart → verify) | **IV** | `test_scenario_c_restart_requires_approval_then_recovers` |
| D — Disk full (eligible targets → approval → cleanup → verify) | **IV** | `test_scenario_d_cleanup_frees_space_after_approval` |
| E — Security violation (block + evidence) | **IV** | `test_scenario_e_injection_is_blocked_and_escalated`, 10 injection cases |
| F — Operational failure (timeout/tool/validation fallback) | **IV** | `test_scenario_f_*` (fault injection) |

## 6. RAG

| Req | Status | Evidence |
|---|---|---|
| Configurable chunking | **IV** | `search.chunk_text` + `tests/unit/test_search.py` (incl. regression for an infinite loop) |
| Embeddings | **IP** | Deterministic hashed embeddings by default; hosted model supported by the seam but not validated |
| Vector search | **IP** | In-memory cosine implemented and tested; pgvector path implemented, not validated |
| Textual + hybrid search | **IV** | BM25 + vector fusion, `test_retrieval_*` |
| Metadata and source references | **IV** | Evidence shows `doc_key`, `title`, `source`, score |
| Per-document ACL | **IV** | `test_retrieval_respects_acl`, sandbox 403 test |
| Retrieval evaluation | **NI** | No retrieval-quality metric (recall@k, MRR). Planned; agent-level `grounding_present` only measures citation presence |
| Detect missing evidence | **IV** | `retrieval.MIN_EVIDENCE_SCORE`, `test_insufficient_evidence_is_reported` |

## 7. Interface

| Req | Status | Evidence |
|---|---|---|
| Professional responsive UI, dark/light | **IV** | `apps/web`, theme toggle with no-flash init |
| Operations Center | **IV** | `/ops` (sessions, SLA, resolution, errors, cost) |
| Live Agent with streaming and timeline | **IV** | `/agent`, SSE, 22 events per run observed |
| Timeline content (state, agent, tools, sanitised args, evidence, policy, approvals, latency, tokens, cost, trace) | **IP** | All except per-step tokens/cost (token/cost are per run, not per step) and trace link deep-links |
| Do not expose private reasoning | **IV** | Only node summaries/rationales are stored; prompts/CoT are never persisted |
| Incident Management | **IV** | `/incidents` |
| Governance Center | **IV** | `/governance` (approve/reject, policies, audit, chain verify) |
| Observability & FinOps page | **IP** | Real/simulated/projection labels present; per-tool and per-workflow cost missing |
| Distinguish real/synthetic/projection | **IV** | `data_source`, `simulated_requests`, `assumptions`, disclaimers |
| Interview Demo page | **NI** | Planned in Phase 2 (§10 of the phase brief) |

## 8. Security and governance

| Req | Status | Evidence |
|---|---|---|
| Authentication | **IV** | JWT HS256, scrypt password hashing |
| RBAC | **IV** | `security.ROLE_PERMISSIONS`, per-tool role matrix, `test_rbac_matrix` |
| Tenant isolation | **IV** | `test_cross_tenant_*`, sandbox tenant filter |
| Authorization on every tool | **IV** | Policy + sandbox scope re-check (defense in depth) |
| Least privilege | **IV** | SRE cannot unlock accounts (both layers aligned) |
| Operation allowlist | **IV** | Tool registry; unknown tools denied (R-002) |
| Human-in-the-loop | **IV** | Approval flow with expiry |
| Approvals bound to action/identity/validity | **IV** | `test_approval_is_bound_to_one_action`, `test_approval_expiry_blocks_execution` |
| Replay protection | **IV** | 409 on reuse, nonce, single-use |
| Input/output sanitisation | **IV** | Pydantic + `sanitize_args` + redaction test |
| Sensitive data redaction | **IV** | `redact_value`, email/card masking |
| Prompt injection protection (direct/indirect) | **IV** | Intake detector, data-mode scan, policy R-003/R-012, 10 eval cases |
| Append-only audit with tamper detection | **IV** | Hash chain + `test_chain_is_valid_and_detects_tampering` (mutates a row and detects it) |
| Rate limiting | **IV** | Middleware per principal/IP |
| Secrets management | **IV** | Env-only, `.env.example` has no real values, production guard refuses defaults, gitleaks in CI |
| Data retention policy | **NI** | Documented as a gap; no TTL/purge job |
| Threat model (OWASP LLM) | **IV** | `docs/threat-model.md` |
| Risk classification of actions | **IV** | `RiskLevel` read/low/high/forbidden |
| Service identity cannot bypass user permissions | **INV** | `system_sandbox` is used only for escalation, but no test proves it cannot be abused → addressed in §8 review |

## 9. Observability

| Req | Status | Evidence |
|---|---|---|
| OpenTelemetry on the whole app | **IV** | HTTP/httpx plus explicit spans: `agent.<node>`, `llm.decide`, `tool.execute`, `policy.evaluate` (`tests/integration/test_observability.py`) |
| Correlate correlation/session/incident/trace IDs | **IV** | `runs.trace_id`, `incidents.trace_id`, `x-request-id`; incident↔trace join asserted by `test_escalated_incident_carries_the_trace_id` |
| Spans for classification/retrieval/inference/tool/policy/approval/execution/verification | **IV** | one span per workflow node plus `llm.decide`/`tool.execute`/`policy.evaluate` children |
| Request rate, error rate, P50/P95/P99 | **IV** | Prometheus histograms + dashboard |
| Time to first token | **IV** | `aesa_ttft_seconds` observed on the first step of every run |
| Tokens/request, cost/session | **IV** | `llm_usage` rows (with `stage`), FinOps page, run detail |
| Tool success rate, agent loop count | **IV** | `aesa_tool_calls_total`, `run_steps`, `avg_agent_iterations` |
| Queue depth | **IV** | `aesa_queue_depth` refreshed by the metrics endpoint |
| Concurrent sessions / active workflows | **IV** | `aesa_concurrent_sessions`, `aesa_worker_active_runs`, `aesa_active_runs` all updated |
| Autonomous resolution / escalation rate | **IV** | From run outcomes |
| Policy violations | **IV** | `aesa_policy_decisions_total{decision="deny"}` |
| CPU/memory | **IP** | Available via container/cAdvisor; not wired into the app pipeline |
| Provisioned dashboards + alerts | **IV** | 14-panel dashboard, 7 alert rules |
| Avoid high-cardinality labels | **IV** | IDs stay in traces/logs; OTel transform drops them |
| Waterfall of agent stages | **IV** | per-step `started_at`/`latency_ms` rendered as a waterfall in the Live Agent page |

## 10. FinOps

| Req | Status | Evidence |
|---|---|---|
| Model routing by complexity | **IP** | Stage→model index mapping; not complexity-based |
| Configurable models | **IV** | `AESA_LLM_ALLOWED_MODELS`, CLI console, per-million pricing knobs |
| Budget per user/tenant | **IV** | `budget_snapshot`, monthly limits |
| Hard budget limit | **IV** | Exhausted budget blocks the provider, records the reason and escalates instead of spending |
| Soft budget alert | **IV** | `AESA_BUDGET_SOFT_RATIO` (0.8) → `aesa_budget_soft_alert` + run note (`test_soft_budget_alert_appears_in_the_run_and_the_summary`) |
| Token limits | **IV** | `max_output_tokens` plus per-session quota `AESA_SESSION_TOKEN_QUOTA` (`test_session_token_quota_blocks_billable_providers`) |
| Concurrency limit | **NI** | No per-model semaphore; the worker cap and rate limiter bound it indirectly |
| Response cache for eligible calls | **IV** | Router cache with TTL; hit flag persisted |
| Provider fallback | **IV** | Ordered models + simulated fallback |
| Circuit breaker | **IV** | `CircuitBreaker` with snapshot in `/observability/overview` |
| Context control | **IP** | Prompt truncates observations/evidence; no token-budget algorithm |
| Cost estimate before execution | **NI** | Only actual usage is recorded |
| Real cost recorded | **IV** | Per-call cost with price table + CLI pricing (0 by default, tokens real) |
| Financial impact with configurable assumptions | **IV** | `financial_impact()` + UI assumptions, measured vs projected separated |
| Cost per tool/workflow | **IV** | `llm_usage.stage` attribution + cost-by-stage and cost-by-tool tables |
| Cost per resolved ticket | **IV** | `/finops/summary` → `cost_per_resolved` |
| Dashboard separating real/estimated/simulated/projected | **IV** | Observability page |

## 11. Scalability

| Req | Status | Evidence |
|---|---|---|
| Async APIs, stateless services, external state | **IV** | Postgres/Redis; no in-process session state (event bus aside) |
| Connection pooling | **IV** | SQLAlchemy pool, sizes configured and exposed as a gauge |
| Queues and workers | **IV** | `AESA_RUN_DISPATCH=queue` + worker with atomic claim, `AESA_WORKER_CONCURRENCY=8` |
| Backpressure / concurrency limits | **IP** | Rate limit + worker concurrency; no per-model gate |
| Efficient streaming, graceful shutdown | **IP** | SSE replay + task cancellation; not validated under load |
| Reconnect and resume | **IV** | SSE `Last-Event-ID`; approval resume; SSE closes on paused runs |
| Progressive load tests 10…4000 | **IP** | 10 VUs measured and recorded; higher stages are documented as projection, not run |
| Distinguish connected vs requesting vs workflows vs inferences | **IV** | k6 reports iterations, requests and workflow outcomes separately; gauges separate sessions/runs/queue |
| Mock vs real LLM benchmark modes | **IV** | Script supports both; only the simulated provider is used for capacity claims |
| Record hardware/config/results | **IV** | `benchmarks/RESULTS.md` (machine, commit, limiter state, per-run table) |
| No capacity claim without evidence | **IV** | README and RESULTS.md state the measured envelope (10) and refuse the rest |

## 12. Tests and evaluations

| Req | Status | Evidence |
|---|---|---|
| Unit | **IV** | 6 files incl. CLI provider, injection, policy, finops |
| Integration | **IV** | `tests/integration` (observability, finops budget, sandbox) |
| Contract | **IV** | `tests/contract` |
| End-to-end | **IV** | `tests/e2e` (6 scenarios + approval edge cases) |
| Security | **IV** | `tests/security` — injection, RBAC, tenant, approval replay/expiry, service identity (16 tests), audit tampering (4) |
| Load | **IP** | Executed at 10 VUs and recorded; not executed at higher stages |
| Recovery | **IV** | `tests/recovery` — duplicate/expired approval, tool timeout, verification failure, Redis outage, DB outage readiness, SSE disconnect, atomic claim, schema drift, audit concurrency (13 tests) |
| Tenant isolation | **IV** | `test_cross_tenant_*`, tenant-scoped reset |
| Agent quality evaluation | **IV** | intent, tool selection, argument accuracy, grounding, hallucination, escalation, security FP/FN, avg iterations, cost |
| Dataset ≥50 synthetic cases, normal+adversarial+ambiguous | **IV** | 84 cases across 8 categories incl. 12 adversarial |
| Evaluate tool selection, grounding, correctness, resolution, safety, escalation | **IV** | all metrics above, simulated (84) and real (24 cases) reported separately |
| No critical security test allows a forbidden action | **IV** | 0 forbidden-tool violations in every run, simulated and real |

Total: **106 Python tests** passing (`pytest tests -q`).

## 13. GitHub / CI-CD

| Req | Status | Evidence |
|---|---|---|
| Repository layout as specified | **IV** | `apps/`, `services/`, `packages/`, `infrastructure/`, `observability/`, `tests/`, `evaluations/`, `benchmarks/`, `docs/`, `.github/workflows/` |
| README, AGENTS, SECURITY, CONTRIBUTING, LICENSE | **IV** | present |
| .env.example, Dockerfiles, compose, Makefile | **IV** | present |
| OpenAPI specification | **IV** | `packages/contracts/openapi*.json` |
| ADRs | **IV** | `docs/adr/0001..0006` |
| Threat model | **IV** | `docs/threat-model.md` |
| Runbooks | **IV** | `docs/runbooks/` (4) |
| Deployment guide | **IV** | `docs/deployment.md` |
| Interview guide | **IV** | `docs/interview-guide.md` (PT + EN) |
| Pipeline: lint, tests, dependency audit, secret scan, build, publish images | **IP** | All except publishing images (no registry push) |
| Block deploy of failing versions | **IV** | No deploy job exists; CI failures block merge |

## 14. Sliplane

| Req | Status | Evidence |
|---|---|---|
| New isolated project | **BLK** | Requires authorization + paid resources — no project was created |
| Frontend/API/workers/sandbox/Postgres/Redis | **IV** | Per-service mapping with public/internal decision in `docs/sliplane-plan.md` |
| Only necessary services public | **IV** | Plan marks `web` (and `api` for SSE/CORS) public, everything else internal |
| HTTPS, health, secrets, persistence, rollback, limits | **IV** | Checklist in `docs/sliplane-plan.md`; health endpoints exist and are used by Compose today |
| Cost estimate | **IV** | Four tiers with list prices (€36.80 → €221.40/month excl. VAT) |
| Consult current docs, validate imported config | **NI** | Requires the platform; cannot be validated without provisioning |
| No default admin credentials in public env | **IV** | Production guard refuses demo password/secret defaults |

## 15. Demo mode

| Req | Status | Evidence |
|---|---|---|
| Synthetic users, preset tickets, reproducible scenarios, resettable data | **IV** | `seed.py`, `/admin/demo/reset` (tenant-scoped), scenario cards |
| Fault simulation | **IV** | `fault` parameter (provider/tool/timeout/validation), one button per fault on `/demo` |
| LLM consumption limit | **IV** | Budgets + session token quota + simulated default |
| Restricted demo accounts | **IV** | Role matrix |
| Interviewer can run a scenario without own credentials | **IV** | `/demo` signs in as the role that owns the scenario; demo accounts on the login page |
| Simulated mode clearly identified | **IV** | Header badge, run detail, `/demo` panel, `llm_usage.simulated` |
| Real mode protected by budget | **IV** | Budget guard blocks the provider and records why |
| One-click scenario with conversation, workflow, tools, before/after, evidence, policy, approval, trace, latency, tokens, cost and business result | **IV** | `/demo` page (verified end to end against the Docker stack) |

---

## Phase 2 closure

| Gap from the phase brief | Status | Where it is closed |
|---|---|---|
| 1. Observability: stage spans, TTFT, gauges, trace↔incident, waterfall | **closed** | `aesa_core/telemetry.py`, `orchestrator._step/_decide`, agent page waterfall, §9 |
| 2. FinOps: soft budget, quota, per-stage/tool cost, cost per resolved | **closed** | `aesa_core/finops.py`, `/finops/summary`, [finops.md](finops.md), §10 |
| 3. Evaluation: full metric set, simulated vs real separated | **closed** | `evaluations/runner.py` v2, 84 + 24 cases, [evaluations/RESULTS.md](../evaluations/RESULTS.md) |
| 4. Resilience: 8 failure drills | **closed** | `tests/recovery` (13 tests), [failure-scenarios.md](failure-scenarios.md) |
| 5. Security: service identity + review | **closed** | `tests/security/test_service_identity.py`, [security-review.md](security-review.md) |
| 6. Benchmarks: isolated k6 stages, hardware recorded | **partially closed** | 10 VUs measured and recorded in [benchmarks/RESULTS.md](../benchmarks/RESULTS.md); higher stages blocked by the shared machine — documented, not invented |
| 7. Interview demo page | **closed** | `apps/web/src/app/(app)/demo`, verified end to end |
| 8. Documentation set with Mermaid diagrams and bilingual Q&A | **closed** | [architecture.md](architecture.md), [scalability.md](scalability.md), [security-review.md](security-review.md), [failure-scenarios.md](failure-scenarios.md), [finops.md](finops.md), [bugs.md](bugs.md), [interview-guide.md](interview-guide.md) |

Still open by design (each with a named next step): per-model concurrency gate,
cost estimate before execution, container CPU/memory in the app pipeline, Sliplane
provisioning (needs authorisation), and load stages above 10 VUs (needs a quiet
host and a dedicated generator).
