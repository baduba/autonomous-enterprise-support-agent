# Contributing

## Local setup

```bash
cp .env.example .env
make install   # uv venv + python deps + npm ci
make test      # python suite
make lint      # ruff + tsc
```

## Ground rules

1. **Never commit secrets.** `.env` is git-ignored; `.env.example` documents the variables only.
2. **Never weaken the policy engine to make a test pass.** If a rule is wrong, change the rule and
   add a test that describes the desired behaviour.
3. **No fabricated data.** Metrics, benchmarks and evaluation numbers must come from a real run;
   anything projected is labelled as such.
4. **Synthetic data only.** No real tenant, user, host or credential enters the repository.
5. Small, focused commits. Each one should leave `make test` and `make lint` green.

## Changing behaviour

| Change | Also update |
|---|---|
| New tool | `policy/registry.py` (ToolSpec), tool handler, `tests/`, tool catalog test |
| New policy rule | `policy/engine.py`, `routes/catalog.py` (POLICY_RULES), policy tests |
| New workflow state | `workflow/state.py`, `workflow/graph.py`, timeline rendering |
| New metric | `telemetry.py`, Grafana dashboard, alert rule if actionable |
| New API field | `schemas.py`, contract test, web types in `lib/api.ts` |

## Code style

- Python: `ruff check` + `ruff format` (line length 100).
- TypeScript: strict mode, `npm run typecheck` must pass.
- Comments explain *why*, not *what*.
