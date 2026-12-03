# Runbook — LLM provider outage

**Alert:** `AesaLlmCircuitOpen`, or latency/error spikes in `LLM latency p95 by model`.

1. Confirm the provider status page and the API key validity (rotation is the usual cause).
2. The circuit breaker opens after 3 consecutive failures per model and retries after 60s; no
   action is required for a short blip.
3. Sustained outage: set `AESA_LLM_MODE=simulated` to keep the demo functional, and tell users
   the answers are degraded (the UI shows `LLM simulado`).
4. Budget exhaustion produces the same fallback with the reason `budget_exceeded`; check
   `Observability → budget`.
5. Post-incident: review escalation rate and the runs that fell back, and record the window.
