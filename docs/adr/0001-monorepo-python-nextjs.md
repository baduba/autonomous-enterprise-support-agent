# ADR 0001 — Monorepo with a Python backend and a Next.js frontend

- Status: accepted
- Date: 2025-01-10

## Context
The deliverable must show agent orchestration, policy, RAG, sandbox integrations, observability
and a professional UI. One repository keeps contracts, tests and docs versioned together.

## Decision
Single repository with `services/*` (Python 3.12) and `apps/web` (Next 16 + React 19),
shared configuration in `pyproject.toml` and `docker-compose.yml`. Cross-language contracts
live in `packages/contracts`.

## Consequences
- Atomic changes across API and UI, one CI pipeline, one compose file.
- Two toolchains in CI (uv and npm) — accepted for the clarity gains.
- The frontend consumes the API over HTTP only; no shared code generation step yet.
