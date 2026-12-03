SHELL := /bin/bash
.DEFAULT_GOAL := help
COMPOSE := docker compose
PY := .venv/bin/python
PIP := .venv/bin/pip

help: ## Show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-18s\033[0m %s\n", $$1, $$2}'

install: ## Create the venv and install python + web dependencies
	uv venv --python 3.12
	uv pip install -e ".[dev]"
	cd apps/web && npm ci --no-audit --no-fund

install-llm: ## Add the optional real-provider extra (LiteLLM)
	uv pip install -e ".[dev,llm]"

up: ## Start the full local stack (postgres, redis, sandbox, api, worker, web)
	$(COMPOSE) up -d --build
	@echo "web  http://localhost:3000"
	@echo "api  http://localhost:8080/docs"

up-observability: ## Start the stack including Prometheus, Grafana, Tempo and OTel
	AESA_OTEL_ENABLED=true $(COMPOSE) --profile observability up -d --build
	@echo "grafana http://localhost:3001 (admin / demo-only-ChangeMe1)"
	@echo "prometheus http://localhost:9090"

down: ## Stop the stack
	$(COMPOSE) down

down-volumes: ## Stop the stack and delete local data volumes
	$(COMPOSE) down -v

dev-api: ## Run the sandbox and API locally with autoreload
	@echo "Run in two terminals: make dev-sandbox | make dev-api-only"

dev-sandbox: ## Run the sandbox service with autoreload
	AESA_SANDBOX_SERVICE_TOKEN=dev-token uvicorn aesa_sandbox.main:app --reload --port 8081

dev-api-only: ## Run the API with autoreload (expects sandbox on :8081)
	AESA_SANDBOX_SERVICE_TOKEN=dev-token AESA_SANDBOX_BASE_URL=http://127.0.0.1:8081 \
	AESA_JWT_SECRET=dev-secret-0123456789abcdefghijklmnop AESA_DEMO_MODE=true \
	uvicorn aesa_api.main:app --reload --port 8080

dev-web: ## Run the Next.js dev server
	cd apps/web && npm run dev

test: ## Run the python test suite
	pytest tests -q

test-unit: ## Run unit tests only
	pytest tests/unit -q

test-security: ## Run the security suite
	pytest tests/security -q

lint: ## Lint python and typecheck the web app
	ruff check .
	ruff format --check .
	cd apps/web && npm run typecheck

format: ## Auto-format python code
	ruff check . --fix
	ruff format .

build-web: ## Production build of the web app
	cd apps/web && npm run build

eval: ## Run the agent evaluation dataset
	$(PY) -m evaluations.runner --dataset evaluations/cases/agent_cases.jsonl --report evaluations/report.json

bench-mock: ## k6 benchmark against the simulated LLM (10 virtual users, 2 minutes)
	k6 run benchmarks/k6/load_mock_llm.js

seed: ## Seed demo identity, knowledge and tickets (idempotent)
	$(PY) -m aesa_api.seed_cli

reset: ## Reset the demo data
	curl -s -X POST http://localhost:8080/api/v1/admin/demo/reset -H "Authorization: Bearer $$(make -s token)" || true

clean: ## Remove caches and local artifacts
	rm -rf .pytest_cache .ruff_cache .mypy_cache htmlcov coverage.xml
	find . -name "__pycache__" -type d -prune -exec rm -rf {} +

.PHONY: help install install-llm up up-observability down down-volumes dev-sandbox dev-api-only dev-web \
        test test-unit test-security lint format build-web eval bench-mock seed reset clean
