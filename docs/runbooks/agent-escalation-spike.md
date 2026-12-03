# Runbook — escalation spike

**Alert:** `AesaEscalationRateHigh` (escalations > 35% of runs over 30 min).

1. `Observability → models` and the `Agent runs by outcome` panel: is the spike in
   `escalated` or in `failed`?
2. Check `policy decisions`: a jump in `deny` means injection or a broken integration, not
   agent quality.
3. `Tool calls by status`: if a specific tool shows errors, confirm the sandbox is healthy
   (`GET /readyz` on the sandbox service).
4. If `AesaLlmCircuitOpen` is firing, the agent is degraded to the fallback provider; restore
   the provider first, then re-check.
5. Inspect three escalated runs: `GET /api/v1/runs/{id}` → `verification.summary` says why the
   action did not prove out.
6. Escalate to the owning team only if the cause is outside the platform.
