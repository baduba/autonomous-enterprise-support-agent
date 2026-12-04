# Documentation

| Document | What it answers |
|---|---|
| [architecture.md](architecture.md) | How the services fit together, the 12-state workflow, approval state machine, scaling model, limitations |
| [scalability.md](scalability.md) | What was measured, what the numbers imply, and what must change for 4,000 sessions |
| [security-review.md](security-review.md) | OWASP LLM Top 10 evidence review, approval integrity, open items |
| [failure-scenarios.md](failure-scenarios.md) | 12 failure drills with the test that proves each one |
| [bugs.md](bugs.md) | 24 bugs found by running the system: symptom → root cause → fix → regression test |
| [finops.md](finops.md) | Attribution (tenant, user, run, stage, tool), limits, unit economics, cost levers |
| [sliplane-plan.md](sliplane-plan.md) | Hosting plan with real list prices; **not provisioned**, needs authorisation |
| [demo.md](demo.md) | Accounts and the six scenarios, step by step |
| [deployment.md](deployment.md) | Docker Compose and Sliplane, production checklist |
| [threat-model.md](threat-model.md) | Threats mapped to controls and to the tests that prove them |
| [interview-guide.md](interview-guide.md) | 15-minute walkthrough and the questions this design answers (PT + EN) |
| [adr/](adr) | Why the key decisions were made |
| [runbooks/](runbooks) | What to do when escalation spikes, the provider is down, the DB saturates or the demo needs a reset |

Related artefacts outside `docs/`:

- `evaluations/RESULTS.md` — simulated vs real-LLM results, kept separate, with the overfitting caveat
- `evaluations/report-simulated.json` (84 cases), `evaluations/report-real-*.json` (real console LLM)
- `benchmarks/RESULTS.md` — measured capacity, hardware, config and the commands used
- `packages/contracts/openapi*.json` — the HTTP contracts, generated from the apps
- `observability/` — Prometheus rules, Grafana dashboard, OTel collector and Tempo configs
