# Documentation

| Document | What it answers |
|---|---|
| [architecture.md](architecture.md) | How the services fit together, the 12-state workflow, scaling model, limitations |
| [demo.md](demo.md) | Accounts and the six scenarios, step by step |
| [deployment.md](deployment.md) | Docker Compose and Sliplane, production checklist |
| [threat-model.md](threat-model.md) | Threats mapped to controls and to the tests that prove them |
| [interview-guide.md](interview-guide.md) | 15-minute walkthrough and the questions this design answers |
| [adr/](adr) | Why the key decisions were made |
| [runbooks/](runbooks) | What to do when escalation spikes, the provider is down, the DB saturates or the demo needs a reset |

Related artefacts outside `docs/`:

- `evaluations/report.json` — measured agent quality on the 72-case dataset
- `benchmarks/README.md` / `benchmarks/RESULTS.md` — how to measure, and what has been measured
- `packages/contracts/openapi*.json` — the HTTP contracts, generated from the apps
- `observability/` — Prometheus rules, Grafana dashboard, OTel collector and Tempo configs
