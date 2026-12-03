# Deployment guide

Two paths: Docker Compose for a local or single-host demo, and Sliplane for a hosted demo.

## Docker Compose (local / single host)

```bash
cp .env.example .env          # set AESA_JWT_SECRET and AESA_SANDBOX_SERVICE_TOKEN
make up                       # postgres, redis, sandbox, api, worker, web
make up-observability         # + prometheus, grafana, tempo, otel-collector
```

Public ports: `3000` (web), `8080` (API). Postgres, Redis, sandbox, worker and the
observability backends stay on the internal network.

Health checks are defined per service; `docker compose ps` must show `healthy` before a demo.

### Port collisions

Every published port can be remapped without editing the compose file:

```bash
AESA_API_PORT=18080 AESA_WEB_PORT=13000 AESA_GRAFANA_PORT=13001 AESA_PROMETHEUS_PORT=19090 \
AESA_PUBLIC_API_URL=http://localhost:18080/api/v1 \
AESA_CORS_ORIGINS=http://localhost:13000 make up
```

`AESA_PUBLIC_API_URL` is baked into the web build, and `AESA_CORS_ORIGINS` must contain the
origin the browser actually uses — both must be set together when the web port changes.

### Production checklist

- [ ] `AESA_ENV=production`, `AESA_DEMO_MODE=false`
- [ ] `AESA_JWT_SECRET` ≥ 32 random bytes, `AESA_SANDBOX_SERVICE_TOKEN` rotated
      (the app refuses to start in production with the development defaults)
- [ ] `AESA_SEARCH_BACKEND=pgvector` for larger corpora
- [ ] Real provider configured (`AESA_LLM_MODE=litellm`) with budgets set **or** simulated
      mode explicitly accepted
- [ ] TLS terminated by the platform/reverse proxy; HSTS enabled there
- [ ] Backups for Postgres and the sandbox volume
- [ ] Alerting on `AesaHighErrorRate`, `AesaLlmCircuitOpen`, `AesaBudgetBurn`

## Sliplane

Sliplane runs services from a Git repository with per-service configuration. Create a **new,
isolated project** — never modify an existing one.

1. **Create the project** `aesa` and add a Postgres service; enable the pgvector extension
   (`CREATE EXTENSION IF NOT EXISTS vector;`) if you use `AESA_SEARCH_BACKEND=pgvector`.
2. **Redis** service for the event bus and cache.
3. **sandbox** from `infrastructure/docker/sandbox.Dockerfile`: internal only, attach a
   persistent volume at `/app/data`.
4. **api** from `infrastructure/docker/api.Dockerfile`: expose publicly, add env vars from
   `.env.example` (use Sliplane secrets for the token and JWT secret). Point
   `AESA_SANDBOX_BASE_URL` at the sandbox internal address, e.g. `http://sandbox:8081`.
5. **worker** from `infrastructure/docker/worker.Dockerfile` with `AESA_RUN_DISPATCH=queue`:
   internal only, no public port.
6. **web** from `apps/web/Dockerfile`, build arg
   `NEXT_PUBLIC_API_BASE_URL=https://<api-domain>/api/v1`. Expose publicly.
7. Attach the domain to **web** only; set `AESA_CORS_ORIGINS` on the API to that domain.
8. Configure health checks: `/healthz` and `/readyz` for the API, `/healthz` for the sandbox,
   `/login` for the web app.
9. Set resource limits per service and enable rollback on the last good deployment.

Validate the imported configuration before announcing the demo: check that only web and API
are reachable from the internet, and that `/metrics` is **not** publicly exposed (bind it to the
internal network or put it behind the observability proxy).

Consult the platform's current documentation before deploying; interfaces change.

### What is intentionally not automated

No deployment script pushes to Sliplane from CI. Publishing requires a human decision, and the
repository must never contain platform credentials.
