# ADR 0005 — Append-only audit with a per-tenant hash chain

- Status: accepted
- Date: 2025-01-10

## Context
Auditability is a product requirement. A mutable table cannot demonstrate integrity, and a
centralised log service is out of scope for a self-contained deployment.

## Decision
Each `audit_log` row commits to the previous row's hash (`sha256` over a canonical JSON of the
entry plus `prev_hash`), sequenced per tenant. `GET /audit/verify` recomputes the chain and
returns the first broken sequence.

## Consequences
- Editing or deleting a row breaks verification from that point onward.
- Verification is O(n) per tenant; acceptable for demo volumes, batched checkpoints would be
  needed at scale.
- Appends are serialised per tenant; concurrent writers retry once on unique-constraint
  conflict.
