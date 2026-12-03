# Runbook — database saturation

**Signal:** p95 latency climbing while `db_pool_saturation` (sandbox) or Postgres
`pg_stat_activity` shows a full pool.

1. `Observability → HTTP latency p50/p95/p99` — is the slope on API routes only?
2. Postgres: `SELECT count(*), state FROM pg_stat_activity GROUP BY state;` confirm idle-in-
   transaction sessions.
3. Check for long-running `audit_log` verification requests (O(n) per tenant) and for a runaway
   evaluation or benchmark run.
4. Immediate mitigation: scale API replicas, lower `pool_size` per replica so the total fits the
   database limit, and stop non-essential benchmark traffic.
5. Durable fix: add indexes for the reporting queries and move audit verification to a batch job.
