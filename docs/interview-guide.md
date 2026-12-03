# Interview guide

A 15-minute path through the project, plus the questions this design answers.

## 15-minute script

| # | Show | Message |
|---|---|---|
| 1 | `README.md` capability table | This is an agent that acts and proves, not a chatbot |
| 2 | Live Agent → scenario C | Investigation, policy pause, human approval, restart, verification |
| 3 | Governance → pending approval | Approvals are bound to the action, expire, and the requester cannot approve |
| 4 | Same run → timeline | Policy rule ids and sanitised args are shown; private reasoning is not |
| 5 | Scenario E | Injection blocked with zero tool calls and an incident |
| 6 | Governance → audit → verify | Hash chain recomputed; tampering breaks it |
| 7 | Observability | Real telemetry vs synthetic vs projection, cost per model, circuit breaker |
| 8 | `docs/threat-model.md` + `evaluations/report.json` | Threat-by-threat control mapping and measured pass rate |

## Questions and the answers in the code

**"The LLM decides security, right?"**
No. `PolicyEngine` (services/agent/aesa_agent/policy) evaluates ordered rules outside the model;
the model only proposes an action. Unknown tools are denied (R-002).

**"What stops prompt injection?"**
Three layers: intake detection that forces a security classification, data-mode scanning of
untrusted tool output, and policy rules that deny state changes on injection signals. Verified by
`tests/security` and evaluation cases E-01..E-10.

**"How do you know the action worked?"**
`verify_outcome` re-reads the target system after the action and compares expected vs actual.
A failed verification escalates; it never reports success.

**"Which numbers are real?"**
Only what the app measures: step latencies, token counts, costs recorded from usage, run
outcomes. `llm_usage.simulated` marks every simulated call; `financial_impact` separates measured
values from projections with explicit assumptions.

**"Did you load test 4000 users?"**
`benchmarks/RESULTS.md` is empty on purpose. The script and the stages exist; no figure is
published until a run on a documented machine produces one.

**"How would you scale it?"**
Externalised state, stateless services, queue + worker (`AESA_RUN_DISPATCH=queue`), rate limits,
SSE replay with `Last-Event-ID`, backpressure. The bottleneck at high concurrency is the LLM
fan-out, which is where routing, caching and circuit breaking live.

**"What is the weakest part?"**
The simulated provider classifies by keywords and would not survive paraphrase in production;
it exists so the demo is reproducible and free. Swapping in LiteLLM does not change the rest of
the pipeline — that is exactly the seam in `providers/router.py`.

**"What would you do next?"**
Dual approval for privileged targets, Redis-backed rate limiting and caching, real embeddings
with re-ingestion, per-tenant SLO dashboards, and a recorded benchmark on a documented machine.
