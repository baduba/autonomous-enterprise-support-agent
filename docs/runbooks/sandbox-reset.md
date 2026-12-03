# Runbook — restore the demo to a known state

1. As an `admin` user: Governance → *Resetar demo*, or
   `POST /api/v1/admin/demo/reset` with an admin token.
2. The endpoint re-seeds the sandbox (accounts, services, logs, metrics, disks, tickets, KB) and
   clears sessions, runs, approvals, incidents and usage for **that tenant only**.
3. Verify: `GET /v1/identity/accounts/ana.silva` returns `locked`; `/v1/infra/hosts/srv-app-01/disk`
   returns ~93% used; `payments-api` is `degraded`.
4. If the API returns 403 `demo_disabled`, the deployment has `AESA_DEMO_MODE=false` — reset is
   intentionally unavailable outside demo mode.
5. Never use this endpoint in a real environment: it deletes tenant data by design.
