from __future__ import annotations

import os
import socket
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """Runtime configuration.

    Every value is overridable through ``AESA_*`` environment variables. Secrets
    have no usable defaults outside of demo mode so that a misconfigured
    deployment fails loudly instead of running with a guessable key.
    """

    model_config = SettingsConfigDict(
        env_prefix="AESA_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    env: str = "development"
    log_level: str = "INFO"
    demo_mode: bool = True
    # Failure Lab: injeção de falhas controlada, só no ambiente de demonstração.
    demo_faults_enabled: bool = False
    # Segredo compartilhado com o BFF do web. Quando definido, /api/v1 exige
    # o header X-AESA-Gate — impede acesso indireto à API sem passar pelo portão.
    api_gate_secret: str = ""
    demo_password: str = "demo-only-ChangeMe1"

    database_url: str = "sqlite+aiosqlite:///./data/aesa.db"
    redis_url: str | None = None
    search_backend: str = "memory"  # memory | pgvector
    embedding_dim: int = 384

    jwt_secret: str = "insecure-development-secret-change-me"
    jwt_algorithm: str = "HS256"
    jwt_ttl_seconds: int = 3600
    jwt_issuer: str = "aesa"
    cors_origins: str = "http://localhost:3000"

    sandbox_base_url: str = "http://localhost:8081"
    sandbox_service_token: str = "sandbox-development-token"
    sandbox_database_url: str = "sqlite+aiosqlite:///./data/sandbox.db"
    sandbox_timeout_seconds: float = 10.0

    llm_mode: str = "simulated"  # simulated | litellm | cli | openai
    # OpenAI-compatible gateway (OpenAI, Azure-compatible, Gemini compat, vLLM,
    # Ollama, or the local mock used by the tests). Never required for the demo.
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_auth_header: str = "Authorization"
    llm_auth_prefix: str = "Bearer "
    llm_max_retries: int = 2
    llm_retry_base_seconds: float = 0.5
    llm_cli_command: str = ""
    llm_cli_timeout_seconds: int = 120
    llm_cli_model: str = "cli/console"
    # Console CLIs rarely publish per-token pricing. Set these to the plan's
    # effective rate so reported cost is real instead of silently zero.
    llm_cli_input_usd_per_million: float = 0.0
    llm_cli_output_usd_per_million: float = 0.0
    llm_fallback_models: str = "openai/gpt-4o-mini"
    llm_allowed_models: str = "openai/gpt-4o-mini,anthropic/claude-3-5-haiku-latest"
    llm_cache_ttl_seconds: int = 900
    llm_max_output_tokens: int = 800
    # Tarifa usada na reserva de orçamento quando o provider configurado não
    # publica preço (mantida separada das tarifas do console CLI).
    llm_input_usd_per_million: float = 3.0
    llm_output_usd_per_million: float = 15.0
    # Concorrência por modelo: protege o provider (e o orçamento) de rajadas.
    llm_max_concurrency: int = 4
    llm_concurrency_ttl_seconds: int = 120
    # Reserva de orçamento antes da inferência (fração do teto de saída + entrada).
    budget_reservation_enabled: bool = True
    # Backpressure: acima disso, novas mensagens são recusadas com 503.
    max_queue_depth: int = 200
    # DLQ: após N tentativas o run sai da fila ativa e fica para inspeção.
    run_max_attempts: int = 3
    llm_timeout_seconds: float = 45.0

    budget_user_usd_month: float = 5.0
    budget_tenant_usd_month: float = 50.0
    # Tetos diários (0 = desativado): o mensal sozinho permite um único dia
    # consumir o mês inteiro antes de qualquer alerta.
    budget_user_usd_day: float = 1.0
    budget_tenant_usd_day: float = 10.0
    # Validade da reserva: se o worker morrer, o valor volta após esse prazo.
    budget_reservation_ttl_seconds: int = 600
    # Alertas de consumo (percentual do orçamento mensal do usuário).
    budget_alert_thresholds: tuple[int, ...] = (50, 80, 90, 100)
    # Lease/fencing dos workers: heartbeat e teto de vida da posse do run.
    lease_ttl_seconds: int = 120
    # Identidade do worker nas leases; default estável por host evita colisão.
    worker_id: str = Field(default_factory=lambda: f"worker-{socket.gethostname()}-{os.getpid()}")
    lease_heartbeat_seconds: int = 20
    # Tetos por workflow (0 = desativado).
    workflow_max_llm_calls: int = 12
    workflow_max_tokens: int = 40_000
    workflow_max_seconds: float = 180.0
    # TPM/RPM por modelo e provedor (0 = desativado).
    llm_rpm_model: int = 0
    llm_tpm_model: int = 0
    # Teto global de TPM somando todos os tenants: um tenant sozinho pode respeitar
    # o próprio limite e ainda assim estourar a cota do provedor.
    llm_tpm_global: int = 0
    # Se a leitura de governança falhar, negar é mais seguro que liberar.
    governance_fail_closed: bool = True
    # TTL padrão de override administrativo (0 = sem expiração).
    governance_override_ttl_seconds: int = 0
    # Fraction of the budget that raises a soft alert before the hard stop.
    budget_soft_ratio: float = 0.8
    # Hard ceiling of tokens a single session may consume.
    session_token_quota: int = 250_000
    cost_human_ticket_usd: float = 18.50
    cost_human_minutes: float = 22.0
    infra_cost_per_session_usd: float = 0.004
    supervision_cost_ratio: float = 0.12
    usd_brl: float = 5.40

    otel_enabled: bool = False
    otel_endpoint: str = "http://localhost:4318"
    otel_service_name: str = "aesa-api"
    metrics_enabled: bool = True

    run_dispatch: str = "inline"  # inline | queue
    # A single worker used to execute one run at a time, which capped throughput at
    # a few runs per second no matter how many API replicas existed.
    worker_concurrency: int = 8
    worker_metrics_port: int = 9101
    # A run left `running` for longer than this is considered abandoned (worker
    # died mid-flight) and is requeued by the sweeper.
    stale_run_seconds: int = 900
    stale_run_sweep_seconds: int = 60
    rate_limit_requests: int = 120
    # Balde separado para endpoints que disparam inferência (custo real por chamada).
    rate_limit_llm_requests: int = 40
    rate_limit_window_seconds: int = 60
    max_agent_iterations: int = 8
    max_investigation_steps: int = 3
    # Kill switch for the prompt/token optimizations: turning it off restores the
    # pre-optimization prompt shape, which is how the A/B evidence is produced.
    prompt_optimizations: bool = True
    # Exact (not semantic) classification cache: short TTL, tenant-scoped key.
    decision_cache_ttl_seconds: float = 600.0
    decision_cache_max_entries: int = 512
    workflow_timeout_seconds: float = 90.0
    approval_ttl_seconds: int = 900

    @field_validator("database_url")
    @classmethod
    def _normalise_database_url(cls, value: str) -> str:
        if value.startswith("postgres://"):
            return value.replace("postgres://", "postgresql+asyncpg://", 1)
        if value.startswith("postgresql://"):
            return value.replace("postgresql://", "postgresql+asyncpg://", 1)
        return value

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def allowed_models(self) -> list[str]:
        return [m.strip() for m in self.llm_allowed_models.split(",") if m.strip()]

    @property
    def fallback_models(self) -> list[str]:
        return [m.strip() for m in self.llm_fallback_models.split(",") if m.strip()]

    @property
    def is_production(self) -> bool:
        return self.env.lower() in {"production", "prod"}

    def assert_safe_for_production(self) -> list[str]:
        """Return blocking configuration problems for a production deployment."""
        problems: list[str] = []
        if self.is_production:
            if "change-me" in self.jwt_secret or "insecure" in self.jwt_secret:
                problems.append("AESA_JWT_SECRET is still a development default")
            if len(self.jwt_secret) < 32:
                problems.append("AESA_JWT_SECRET must be at least 32 characters")
            if "change-me" in self.sandbox_service_token:
                problems.append("AESA_SANDBOX_SERVICE_TOKEN is still a development default")
            if self.demo_mode:
                problems.append("AESA_DEMO_MODE must be false in production")
        return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
