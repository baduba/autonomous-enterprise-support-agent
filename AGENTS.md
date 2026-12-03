# AGENTS.md — working agreements for AI agents in this repository

## Non-negotiables

1. `make test` and `make lint` must pass before any commit. Do not disable tests to go green.
2. Never add secrets, tokens, real e-mail addresses, internal hostnames or customer data.
3. Never make the model the authority for authorization. New actions go through `PolicyEngine`.
4. Never fabricate metrics, benchmark results or evaluation scores. Record only measured values.
5. Keep code and primary documentation in English; the product UI is bilingual (pt-BR/en-US).

## Where things live

| Task | Start here |
|---|---|
| Agent behaviour | `services/agent/aesa_agent/orchestrator.py` (workflow nodes) |
| Security rules | `services/agent/aesa_agent/policy/` |
| Tool surface | `services/agent/aesa_agent/tools/` + `policy/registry.py` |
| Corporate systems | `services/sandbox/aesa_sandbox/main.py` |
| HTTP contract | `services/api/aesa_api/` + `services/core/aesa_core/schemas.py` |
| UI | `apps/web/src/app` (pages) and `apps/web/src/components` |
| Tests | `tests/{unit,integration,contract,e2e,security}` |

## Definition of done for a change

- Behaviour covered by a test that would fail without the change.
- `docs/` updated when the contract, policy or workflow changes.
- If a policy rule changed, the rule appears in `PolicyRuleOut` catalog and in the tests.
- If a metric was added, it is labelled and does not use high-cardinality labels.

## Useful commands

```bash
make test test-unit test-security   # suites
make eval                           # evaluation dataset -> evaluations/report.json
make up up-observability            # local stack
```
