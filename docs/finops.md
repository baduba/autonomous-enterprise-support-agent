# FinOps

Cost is a first-class part of the design, not a dashboard bolt-on: every model call
is attributed, every run reports its own tokens and cost, and the platform refuses
to spend without limits.

## What is attributed

| Dimension | Field | Where it is visible |
|---|---|---|
| Tenant | `llm_usage.tenant_id` | `/finops/summary`, Grafana |
| User | `llm_usage.user_id` | per-user spend vs monthly budget |
| Session | `llm_usage.session_id` | session token quota |
| Run | `llm_usage.run_id` | run detail, `/demo` page |
| **Stage** | `llm_usage.stage` (`classify`, `decide`, `investigate`, `summarise`) | cost-by-stage table |
| **Tool** | tool call attribution | cost-by-tool table |

`stage` exists because "the agent is expensive" is not actionable; "decide is 71% of
spend because the prompt carries every tool schema" is.

## Limits and alerts

| Control | Setting | Behaviour |
|---|---|---|
| Per-user monthly budget | `AESA_BUDGET_USER_USD_MONTH` (5) | Soft stop: the run escalates instead of calling the model |
| Per-tenant monthly budget | `AESA_BUDGET_TENANT_USD_MONTH` (50) | Same, aggregated per tenant |
| Soft threshold | `AESA_BUDGET_SOFT_RATIO` (0.8) | `aesa_budget_soft_alert` = 1 at 80%, logged and shown in the UI |
| Session token quota | `AESA_SESSION_TOKEN_QUOTA` (250 000) | Further model calls in that session are refused with a visible note |
| Investigation depth | `AESA_MAX_INVESTIGATION_STEPS` (3) | Bounds the autonomous loop, the main driver of runaway spend |
| Prompt size | `AESA_LLM_MAX_OUTPUT_TOKENS`, tool schema compaction | Caps the completion side |

Tests: `tests/integration/test_finops_budget.py` (4 tests) — attribution by stage,
soft alert at 80%, quota refusal, projection separation.

## Unit economics (the version a hiring manager asks about)

Measured on this repository:

| Metric | Value | Source |
|---|---|---|
| Tokens per real-LLM case | ~20 000–21 000 | `report-real-adversarial.json`, `report-real-sample12.json` |
| Tokens for the 24-case real phase | 497 698 (241 812 + 255 886) | same |
| Tokens for the 84-case simulated run | 66 917 (synthetic accounting) | `report-simulated.json` |
| Tokens per simulated case | 0 (deterministic double) | `evaluations/report-simulated.json` |
| Cost per resolved ticket | `cost_usd / resolved runs` | `/finops/summary` → `cost_per_resolved` |
| Average agent iterations | measured per window | `/finops/summary` → `avg_agent_iterations` |

### Why the demo reports cost = 0

The real provider is reached through a **CLI console with no per-token billing**
(subscription plan), so the platform records **real tokens** and a **configured
rate of 0**. This is deliberate and stated in the UI and in
[evaluations/RESULTS.md](../evaluations/RESULTS.md): reporting an invented rate
would produce a fake cost curve. Setting
`AESA_LLM_CLI_INPUT_USD_PER_MILLION` and `..._OUTPUT...` turns monetary reporting on
without touching code; the price table for hosted models (`PRICE_TABLE` in
`aesa_core/finops.py`) is already there for the LiteLLM path.

### Cost levers, in order of impact

1. **Fewer decide calls** — the decision prompt is the dominant cost; caching the
   tool catalogue per session already removes the largest repeated block.
2. **Smaller tool schemas** — sending every JSON schema on every call is honest but
   expensive; a per-intent subset is the obvious next step (and is why `stage`
   attribution exists).
3. **Cheaper model for classification** — intent is a small, well-bounded task; a
   small model halves the cost of that stage with no measurable quality loss in the
   simulated comparison.
4. **Cap the investigation loop** — already 3 steps; lowering to 2 cuts the tail
   without affecting the 84-case simulated result.

## Projections vs measurements

`financial_impact()` returns `measured` and `projected` as **separate objects**, and
the UI never mixes them. Projections carry their assumptions in the payload
(`assumptions`), so a reviewer can disagree with the arithmetic instead of guessing
where a number came from.

## What is not measured

- Real hosted-API pricing (no paid key was used).
- Savings from human deflection: the demo has no baseline ticket volume, so any
  "R$ saved" number would be fabricated. The platform reports volume and cost per
  resolved ticket, which is what a real baseline would be multiplied by.
