# Interview guide

A 15-minute path through the project, plus the questions this design answers.

## 15-minute script

| # | Show | Message |
|---|---|---|
| 0 | `/demo` → one click on scenario C | The whole story in one screen: conversation, workflow, tools, policy, approval, evidence, trace, tokens |
| 1 | `README.md` capability table | This is an agent that acts and proves, not a chatbot |
| 2 | Live Agent → scenario C | Investigation, policy pause, human approval, restart, verification |
| 3 | Governance → pending approval | Approvals are bound to the action, expire, and the requester cannot approve |
| 4 | Same run → timeline | Policy rule ids and sanitised args are shown; private reasoning is not |
| 5 | Scenario E | Injection blocked with zero tool calls and an incident |
| 6 | Governance → audit → verify | Hash chain recomputed; tampering breaks it |
| 7 | Observability | Real telemetry vs synthetic vs projection, cost per model and per stage, soft budget |
| 8 | `docs/threat-model.md` + `evaluations/RESULTS.md` | Threat-by-threat mapping and the measured pass rate, simulated and real kept apart |
| 9 | `benchmarks/RESULTS.md` + `docs/bugs.md` | What load actually broke, and the invariants that fixed it |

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
No, and I will not claim it. `benchmarks/RESULTS.md` records 10 concurrent sessions, ~2.4
workflows/s, p95 ≈ 33 ms, 0 errors — measured with k6 on a documented 12-vCPU host. The 4,000
target is a plan in `docs/scalability.md`, including what breaks first (the per-tenant audit
chain is a single writer) and what to change before attempting it.

**"How would you scale it?"**
Externalised state, stateless services, queue + worker (`AESA_RUN_DISPATCH=queue`) with
`AESA_WORKER_CONCURRENCY`, PgBouncer, Redis-backed rate limiting and SSE ring buffer. The
measured bottleneck was not CPU: it was a serial worker and audit-chain contention, both fixed
and covered by regression tests.

**"Tell me about a bug that only appeared under concurrency."**
Two runs of the same tenant computed the same audit `seq`; the retry rolled back the caller's
session, expired its ORM objects and the workflow died with `MissingGreenlet` — 13.8% of runs.
Fixed in three layers: serialise appends per tenant with an advisory lock, isolate the retry in a
savepoint, and hand workflow nodes an `Actor` snapshot instead of live ORM instances.
(`docs/bugs.md` #17.)

**"What is the weakest part?"**
The simulated provider classifies by keywords and would not survive paraphrase in production;
it exists so the demo is reproducible and free. Swapping in LiteLLM does not change the rest of
the pipeline — that is exactly the seam in `providers/router.py`.

**"What would you do next?"**
Dual approval for privileged targets, partition the audit chain so one tenant is not a single
writer, Redis-backed rate limiter and SSE replay, real embeddings with re-ingestion, per-tenant
SLO dashboards, and a multi-stage load test on a dedicated generator.

## Perguntas em português (respostas curtas)

| Pergunta | Resposta |
|---|---|
| "O modelo decide a segurança?" | Não. O `PolicyEngine` avalia regras ordenadas fora do modelo; o modelo apenas propõe. Ferramenta desconhecida é negada (R-002). |
| "Como você impede prompt injection?" | Três camadas: detecção na entrada (força `security_violation`), varredura em modo *data* das saídas de ferramenta e regras de política que negam mutação. Medido com LLM real: 24 casos, 23 aprovados, 5/5 casos de segurança bloqueados, zero execuções proibidas. |
| "Como sabe que a ação funcionou?" | `verify_outcome` relê o sistema alvo e compara esperado × real. Falhou, escala — nunca declara sucesso. |
| "Quais números são reais?" | Latências, tokens e estados de execução medidos. Simulado e real ficam em arquivos separados (`report-simulated.json`, `report-real-*.json`) e nunca são misturados. O custo aparece zerado porque o console não cobra por token — a tarifa é configurável. |
| "Testou 4.000 usuários?" | Não. Medi 10 sessões concorrentes (2,4 workflows/s, p95 33 ms, 0 erro) e documentei o caminho para escala em `docs/scalability.md`. |
| "Qual o ponto mais fraco?" | A detecção de injeção é por padrões, e o provider simulado classifica por palavras-chave. Ambos existem para o demo ser reprodutível e gratuito; a política determinística limita o dano a "não executar". |
| "O que faria diferente com mais tempo?" | Dupla aprovação para alvos privilegiados, particionar a cadeia de auditoria, rate limit no Redis, embeddings reais, teste de carga em gerador dedicado. |
