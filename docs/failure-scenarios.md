# Failure scenarios

Each row is a failure the platform is expected to survive, what the operator sees,
and the test that proves it. Verification: `pytest tests/recovery -q` → 13 tests.

| # | Scenario | Expected behaviour | Test |
|---|---|---|---|
| F1 | Two approvers click approve at the same time | One wins, the other gets 409 and the run executes exactly once | `test_duplicate_approval_decision_is_rejected` |
| F2 | Approval decided after expiry | Nothing executes, the run escalates, the approval is `expired` | `test_expired_approval_never_executes` |
| F3 | Tool call times out | No success claimed, one retry for low risk, then escalated with an incident | `test_tool_timeout_escalates_without_claiming_success` |
| F4 | Verification says the fix did not work | Retry once, then escalate and record the checks that failed | `test_verification_failure_escalates_and_records_incident` |
| F5 | Redis is unavailable | Event bus falls back to in-process delivery; runs still complete | `test_redis_outage_falls_back_to_in_process_bus` |
| F6 | Database is unavailable | `/readyz` reports degraded so the load balancer can drain the pod | `test_database_outage_reports_degraded_readiness` |
| F7 | Browser disconnects mid-run (SSE) | The run finishes; a reconnect with `Last-Event-ID` replays without gaps | `test_sse_disconnect_does_not_break_the_run` |
| F8 | Two workers poll the same queued run | Atomic claim: only one executes it | `test_worker_claim_is_atomic` |
| F9 | Upgraded image against an older database | Additive schema reconciliation repairs missing columns on boot | `test_create_all_adds_columns_missing_from_an_older_release` |
| F10 | Concurrent audit appends for one tenant | Chain stays gapless; caller's session is not poisoned | `test_concurrent_appends_keep_the_chain_gapless` |
| F11 | Model returns malformed tool arguments | One repair round with validation feedback, then a safe fallback | evaluation cases `test_scenario_f_validation_failure_escalates`, `E-*` evaluation cases |
| F12 | Prompt injection in a ticket body | Blocked before execution, run `blocked`, audit entry written | evaluation cases `X-*` (adversarial set) |

## Recovery flow

```mermaid
flowchart TD
  A["Run in flight"] --> B{"Tool executed?"}
  B -- no --> C["escalate_incident (P-severity)"]
  B -- yes --> D{"Verification passed?"}
  D -- yes --> E["resolve + close mirrored ticket"]
  D -- no --> F{"attempts < 2 and risk != high?"}
  F -- yes --> G["retry action once"] --> D
  F -- no --> H["escalate + incident with failed checks"]
  C --> I["audit_and_report (terminal status last)"]
  E --> I
  H --> I
```

## Why the invariants matter more than the retries

Every fix in this list is a **state invariant**, not a timeout bump:

- an approval can only be consumed once (guarded `UPDATE`), so a retry cannot
  duplicate a mutation;
- the audit chain cannot skip or repeat a sequence number (per-tenant lock), so
  tampering detection stays meaningful;
- a run's terminal status is written after the audit entry, so `completed` means
  "the trail is durable";
- the schema is reconciled on boot, so an upgrade cannot leave the database in a
  state where a new column silently breaks every insert.

Retries make failures rarer; invariants make them survivable.

## Chaos knobs available in the demo

`POST /sessions/{id}/messages` accepts `fault` ∈ `provider | tool | timeout | validation`.
The `/demo` page exposes one button per fault, so a reviewer can trigger F3, F4 and
F11 live without editing configuration.
