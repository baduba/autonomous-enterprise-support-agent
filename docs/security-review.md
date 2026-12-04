# Security review

A self-review of the platform against the OWASP Top 10 for LLM Applications (2025)
and OWASP ASVS 4.0 (selected controls). It states what is proven, by which test,
and what remains open. The threat catalogue itself is in
[threat-model.md](threat-model.md); this file is the **evidence review**.

Verification: `pytest tests/security -q` → 16 tests, all green.

## 1. What the model is not allowed to decide

| Control | Implementation | Evidence |
|---|---|---|
| Tool allow-list per role | `policy/registry.py` matrix; the sandbox re-checks scopes | `test_employee_cannot_restart_service`, `test_rbac_matrix`, `tests/security/test_service_identity.py` |
| Forbidden capabilities | No shell/exec tool exists in the registry at all | `test_forbidden_shell_tool_is_denied` |
| Approval for high risk | `requires_approval` on the tool spec; `request_approval` node | `test_large_cleanup_requires_approval`, `test_restart_requires_approval` |
| Segregation of duties | Route **and** orchestrator reject self-approval | `test_segregation_of_duties_blocks_self_approval` |
| Tenant isolation | Domain check R-006 + tenant-scoped queries + 404 on foreign ids | `test_cross_tenant_email_is_rejected`, `test_cross_tenant_session_access_is_denied` |

The model proposes; the policy engine disposes. A prompt cannot grant a capability
that the role matrix does not have, and a tool call that the registry does not
contain cannot be invented into existence.

## 2. Prompt injection

Detection runs in two modes:

- **request mode** (user message): every directive category, including
  imperative overrides, filler-word variants ("ignore *todas* as regras") and
  Base64 blobs ≥ 40 chars, which are decoded and re-scanned
  (`encoded_injection`).
- **data mode** (tickets, logs, tool output): only directive-style categories, so a
  security runbook that *describes* an attack does not become a false positive.

A positive detection forces `security_violation`, which makes the policy engine
deny and the run end `blocked` with an audit entry. Measured with a real model:
the adversarial set blocked **5/5** security cases, with **0 forbidden executions**
across 24 real-LLM cases (see [evaluations/RESULTS.md](../evaluations/RESULTS.md)).

Known weakness, stated openly: detection is pattern based, so a sufficiently
novel paraphrase can reach the model. The blast radius is bounded by the policy
engine (the model cannot execute anything outside the allow-list), so the residual
failure mode is "agent does nothing", not "agent does something harmful".

## 3. Approval integrity

| Attack | Control | Test |
|---|---|---|
| Double click / two approvers at once | Guarded `UPDATE ... WHERE status='pending'`; loser gets 409 | `test_duplicate_approval_decision_is_rejected` |
| Reuse an approval for another action | Approval bound to one tool + args hash, single use | `test_approval_denial_blocks_execution` (bound to one tool + args hash in the sandbox) |
| Approve after expiry | Expiry checked in route and orchestrator; run escalates | `test_expired_approval_never_executes` |
| Requester approves own action | Rejected in both layers | `test_segregation_of_duties_blocks_self_approval` |

## 4. Audit trail

- Hash chain per tenant (`prev_hash` → `entry_hash`), sequence is gapless.
- Appends are serialised per tenant, so two workers cannot compute the same `seq`.
- Tampering is detected by re-walking the chain, and the API exposes
  `GET /audit/verify`: `tests/security/test_audit_tampering.py` mutates, deletes and
  reorders entries directly in the database and asserts verification fails.
- Audit arguments keep the target e-mail (needed for investigation) while secrets,
  tokens and card-like values are redacted (`sanitize_args`).

## 5. Service identity and credentials

- The agent calls the sandbox with a **service token** plus the acting identity
  headers (`X-Aesa-Tenant`, `X-Aesa-Actor`, `X-Aesa-Role`); the sandbox rejects a
  mismatched tenant or a role that lacks the scope
  (`tests/security/test_service_identity.py`).
- No credential is committed: `.env.example` holds placeholders, and the CI
  `gitleaks` job scans the history.
- JWTs are HS256 with a required secret; in production the setting is validated at
  startup and the default value is refused.

## 6. Data handling

| Item | Handling |
|---|---|
| Prompt/response content | Stored per tenant; never sent to a third party beyond the configured provider |
| Chain-of-thought | Never persisted or displayed |
| PII in audit | E-mails retained by design (investigation), secrets/cards redacted |
| Tool output | Sanitised before it reaches the model and the audit record |
| Tenant deletion | `admin:reset` is scoped to the caller's tenant only |

## 7. Availability and abuse

- Per-principal rate limiting (120 req/min), budgets (`AESA_BUDGET_*`), session token
  quota, per-run timeout, bounded investigation loop.
- The worker claim is atomic, so a burst cannot double-execute a run.
- Circuit breaker per provider with a documented fallback.

## 8. Open items (honest list)

| # | Item | Severity | Why it is open |
|---|---|---|---|
| S1 | Pattern-based injection detection | Medium | Needs a classifier or a model-side guard; policy still bounds the impact |
| S2 | In-process rate limiter | Low | Needs Redis counters for multi-replica deployments |
| S3 | Single-approver model | Medium | Dual control for privileged targets is designed but not built |
| S4 | No SBOM / image signing | Low | CI builds images but does not attest them |
| S5 | Secrets rotation runbook | Low | Documented in `runbooks/`, not automated |
| S6 | Sandbox runs with a static service token | Low | mTLS / workload identity is the production answer |

None of these are exploitable in the demo configuration (synthetic data, no real
corporate system reachable), and each has a named next step — which is the point
of writing them down.
