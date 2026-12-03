# ADR 0004 — Human approvals bound to action, target and time

- Status: accepted
- Date: 2025-01-10

## Context
High-risk remediation (service restart, large deletion) must not be fully autonomous, and an
approval must not be reusable or transferable.

## Decision
An approval row stores tool, sanitised args, risk, requester, nonce and expiry (15 min default).
Resuming a run requires: status `pending`, not expired, decision by a principal holding
`approval:decide`, and `requested_by != decided_by` (segregation of duties). The sandbox then
executes with the *service* identity for platform-owned writes, recording the originating actor.

## Consequences
- A denial ends the run as `blocked` without executing anything.
- Expired approvals escalate instead of silently proceeding.
- Replay is rejected (`409 approval_not_pending`).
- Trade-off: single-approver model; dual approval for admin targets is a documented next step.
