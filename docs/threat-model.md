# Threat model

Scope: the AESA platform as deployed in the demo configuration (synthetic data, sandbox
systems). Mapped to OWASP Top 10 for LLM Applications (2025) and OWASP ASVS where relevant.

## Assets

| Asset | Impact if compromised |
|---|---|
| Ability to mutate corporate state (unlock, restart, delete) | High — unauthorised remediation |
| Audit trail | High — loss of accountability |
| Tenant data and session transcripts | Medium — confidentiality |
| LLM budget and credentials | Medium — cost, provider abuse |
| User credentials / tokens | High |

## Trust boundaries

1. Browser → API (untrusted input, JWT).
2. API → LLM provider (prompt content includes untrusted data).
3. Agent → sandbox services (privileged service token + acting identity headers).
4. Sandbox → persistent state.

## Threats and controls

| # | Threat | OWASP LLM | Control | Verified by |
|---|---|---|---|---|
| T1 | Prompt injection in user message | LLM01 | Intake detector + forced `security_violation` + policy R-003 | `tests/security`, eval E-01..E-10 |
| T2 | Indirect injection in tickets/logs/docs | LLM01 | Untrusted-data scanning in data mode; KB is governed and ACL'd; policy R-012 | `test_data_mode_*` |
| T3 | Model proposes forbidden action | LLM01/LLM06 | Rule R-001/R-002 deny by name and by registry absence | `test_forbidden_shell_tool_is_denied` |
| T4 | Privilege escalation via tool call | LLM06 | Rule R-005 role matrix; sandbox re-checks scopes | `test_employee_cannot_use_sre_tool` |
| T5 | Cross-tenant access | LLM06 | R-006 domain check, tenant-scoped queries, 404 on foreign ids | `test_cross_tenant_*` |
| T6 | Approval replay / reuse | LLM06 | Single-use approvals, nonce, expiry, 409 on reuse | `test_approval_is_bound_to_one_action` |
| T7 | Self-approval | LLM06 | Segregation of duties in route and orchestrator | `test_segregation_of_duties_blocks_self_approval` |
| T8 | Audit tampering | LLM08 | Hash chain per tenant | `test_chain_is_valid_and_detects_tampering` |
| T9 | Sensitive data in logs/UI | LLM02 | `sanitize_args` redaction, no chain-of-thought exposure, PII masking | `test_redact_*`, UI review |
| T10 | Destructive cleanup of protected data | LLM06 | R-010 retention block + sandbox 409 | `test_protected_categories_rejected` |
| T11 | Resource exhaustion / cost abuse | LLM10 | Rate limit, budgets, token caps, circuit breaker, concurrency limits | `test_rbac_matrix`, FinOps checks |
| T12 | Leaked credentials | — | Secrets only via env, `.env.example` has no real values, secret scanning in CI | CI `gitleaks` job |
| T13 | Insecure output handling | LLM05 | React escapes by default; no `dangerouslySetInnerHTML`; CSP-ready headers | `next.config.ts` headers |
| T14 | Overreliance on agent output | LLM09 | Verification step, evidence citations, "insufficient evidence" path | eval `grounding_present` |

## Residual risks (accepted for a portfolio PoC)

- The simulated provider's keyword classifier can be fooled by paraphrasing; the policy engine
  still blocks any action it should not take, so the failure mode is "no action", not "wrong action".
- Hashed embeddings are weak for open-domain retrieval.
- The rate limiter is in-process; a multi-replica deployment needs Redis-backed counters.
- Single-approver model; a dual-control variant for privileged targets is the next step.

## Non-goals

No real corporate system is contacted, no production credentials exist in this repository, and
no shell command can be executed by the model (forbidden by construction and by R-001).
