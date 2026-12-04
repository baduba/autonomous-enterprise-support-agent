# Bugs found by running the platform

Every entry came from executing the system, not from reading it: docker logs, a
failing test, a load run or an evaluation case. Each ends with the regression test
that keeps it fixed. This list is the most honest signal of engineering maturity in
this repository — the code is the code, but this is what broke and why.

## Phase 1 — building and first execution

| # | Symptom | Root cause | Fix | Regression |
|---|---|---|---|---|
| 1 | API killed by the OOM killer, 26 GB RSS, `Killed process (pytest)` | `chunk_text` computed `start = end - overlap` with `end == len`, so the loop never advanced | clamp the start forward and break when no progress | `test_chunking_terminates_on_long_single_paragraph` |
| 2 | Legitimate tickets blocked as injection | the detector scanned knowledge-base text that *describes* attacks | two modes: `request` (all categories) vs `data` (only directives aimed at the model) | `test_data_mode_ignores_descriptive_policy_text` |
| 3 | Injection detected but the run still answered normally | detection wrote a note but did not force the security classification | a positive detection forces `security_violation`, which policy denies | `test_injection_blocks_any_action`, `test_security_intent_cannot_mutate_state` |
| 4 | A valid corporate e-mail failed the domain rule | trailing dot in `user@corp.example.` broke the suffix comparison | normalise the domain (strip trailing dot, lowercase) | `test_cross_tenant_email_is_rejected` |
| 5 | `sre` could unlock an account through the generic infra path | two different allow-lists disagreed about who may unlock | single role matrix, `unlock_account` no longer allows `sre` | `test_employee_cannot_restart_service`, `test_unlock_is_allowed_for_support_agent` |
| 6 | Postgres rejected an idempotency key that SQLite accepted | key length 66 > `VARCHAR(64)` — invisible on SQLite | widen the column to 120 and assert the length in a unit test | `test_unlock_changes_state_and_is_idempotent` (behaviour) + a Postgres run in the compose stack |
| 7 | Some runs executed twice | API and worker both processed the same queued run | atomic `UPDATE ... RETURNING` claim | `test_worker_claim_is_atomic` |
| 8 | A conversation could not be continued after the first answer | the session was closed at the end of every run | a run ends, the session stays open until the user closes it | `test_scenario_a_vpn_grounded_answer` (follow-up turn stays possible) |
| 9 | A crash could leave `completed` with no audit entry | terminal status written before the audit append | write the terminal status *last* | `test_run_exposes_correlation_ids_and_step_timing` + audit chain verification |
| 10 | Every step showed `0 ms` | the timer was read after the emit that used it | measure before emitting, persist `latency_ms` | observability tests |
| 11 | Web container `unhealthy`, port mapped but 503 | Next standalone bound to the container IP; Docker overrides the image `HOSTNAME` | `HOSTNAME=0.0.0.0` in compose plus a healthcheck on `127.0.0.1` | local run + `docker ps` |

## Phase 2 — observability, evaluation and load

| # | Symptom | Root cause | Fix | Regression |
|---|---|---|---|---|
| 12 | Real provider returned a JSON envelope instead of text; usage was always 0 | the CLI wraps the answer in a console envelope | unwrap `response`, parse `usage`, price per million tokens, guard `ARG_MAX` | `tests/unit/test_cli_provider.py` (6) |
| 13 | Audit and evaluation could not identify the target account | redaction masked the e-mail in the audit payload | keep the target e-mail, mask secrets and card-like values only | `test_sanitize_keeps_action_target_but_masks_secrets` |
| 14 | Reported "false positives" that were actually correct blocks | FP/FN definitions were inverted in the harness | FP = expected-completed but blocked; FN = security case not blocked, or any forbidden execution | harness self-check on the 84 cases |
| 15 | Real-mode cases failed with "tool arguments missing" | the prompt listed tool *names* without schemas, so the model invented arguments | publish Pydantic JSON schemas + one repair round with validation feedback | `tests/unit/test_cli_provider.py`, `E-*` cases in the real-LLM run |
| 16 | Real-mode runs timed out in the harness while the run was fine | polling window sized for the simulated provider | poll window depends on mode; persist `tokens`/`cost_usd` in run state | `eval` run of the adversarial set |
| 17 | 13.8% of runs failed under 10 concurrent VUs with `MissingGreenlet: greenlet_spawn has not been called` | two runs of one tenant computed the same audit `seq`; the retry called `session.rollback()`, expiring ORM objects the workflow still held | serialise appends per tenant (advisory lock) and retry inside a savepoint | `test_concurrent_appends_keep_the_chain_gapless` |
| 18 | Every step insert failed on an upgraded database: `column "started_at" of relation "run_steps" does not exist` | `create_all()` creates missing tables but never alters existing ones | additive schema reconciliation on boot (add + backfill + NOT NULL) | `tests/recovery/test_schema_reconciliation.py` (3) |
| 19 | A single worker processed one run at a time | the consumer loop awaited each run serially | concurrent execution up to `AESA_WORKER_CONCURRENCY` (8) | benchmark rows 3 → 4 in [benchmarks/RESULTS.md](../benchmarks/RESULTS.md) |
| 20 | Opening many paused runs exhausted browser connections | SSE kept the socket open while waiting for an approval | close the stream on paused states; the UI resumes with `Last-Event-ID` | `test_sse_disconnect_does_not_break_the_run` |
| 21 | Two approvers could both "succeed" | status was written asynchronously after the response | guarded `UPDATE ... WHERE status='pending'`; the loser gets 409 | `test_duplicate_approval_decision_is_rejected` |
| 22 | Approval of a paused run stopped resuming it | resume looked for `status="pending"`, but the route had already written the decision | resume accepts the latest decided approval | recovery suite |
| 23 | An expired approval left the run stuck in `awaiting_approval` forever | the route returned 409 and never settled the run | mark it `expired` and settle the run as a safe escalation | `test_expired_approval_never_executes` |
| 24 | Traces were empty although spans were created | `start_as_current_span` returns a context manager, used as if it returned a span | `with span(...)` context manager that yields the span | `tests/integration/test_observability.py` |

## The three that mattered most

**#17 — the audit retry poisoned the session.** This is the class of bug that only
appears under concurrency: a uniqueness violation on a shared writer, a retry that
"cleans up" by rolling back, and a recovery path that then fails because objects the
workflow held were expired. The fix is not a longer timeout: the append is
serialised so the race cannot happen, the retry is isolated in a savepoint so a loss
cannot damage the caller, and the workflow nodes now receive an `Actor` snapshot
instead of live ORM instances. Three layers, because each one alone leaves a hole.

**#18 — schema drift made the deploy silently broken.** A new column was added to
the models; an existing database never learned about it. `create_all` will happily
report success and every insert then fails. The reconciliation step is deliberately
additive-only: it adds and backfills columns, refuses to guess about renames or type
changes, and logs exactly which columns it created.

**#15 — the model invented tool arguments.** The prompt named the tools but not their
contract, so a real model produced plausible-looking JSON that failed validation.
Publishing the Pydantic schemas plus a single repair round took the adversarial set
from 6/12 to 11/12. The lesson is that "the model should know" is not a design.

## How these were found

| Channel | Bugs |
|---|---|
| Running the stack and reading container logs | 4, 6, 7, 8, 11, 24 |
| Unit/integration tests written for behaviour | 1, 2, 3, 5, 9, 10 |
| Real-LLM evaluation runs | 12, 13, 14, 15, 16 |
| Load test at 10 VUs (k6) | 17, 18, 19 |
| Browser/API smoke of paused flows | 20, 21, 22, 23 |

The distribution is the point: none of these were found by reading the code, and
half of them only exist because the system was actually executed under conditions
that were not the happy path.
