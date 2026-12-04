from __future__ import annotations

import logging
import os
from typing import Any

from prometheus_client import Counter, Gauge, Histogram

logger = logging.getLogger(__name__)

HTTP_REQUESTS = Counter("aesa_http_requests_total", "HTTP requests", ["method", "route", "status"])
HTTP_LATENCY = Histogram(
    "aesa_http_request_duration_seconds",
    "HTTP request latency",
    ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
AGENT_RUNS = Counter("aesa_agent_runs_total", "Agent workflow runs", ["status", "scenario"])
AGENT_LATENCY = Histogram(
    "aesa_agent_run_duration_seconds",
    "End-to-end agent run latency",
    ["scenario"],
    buckets=(0.5, 1, 2, 5, 10, 20, 40, 60, 120),
)
TOOL_CALLS = Counter("aesa_tool_calls_total", "Tool executions", ["tool", "status", "risk"])
POLICY_DECISIONS = Counter(
    "aesa_policy_decisions_total", "Deterministic policy decisions", ["decision", "category"]
)
LLM_REQUESTS = Counter(
    "aesa_llm_requests_total", "LLM calls", ["provider", "model", "simulated", "cached"]
)
LLM_TOKENS = Counter("aesa_llm_tokens_total", "LLM tokens", ["model", "direction", "stage"])
LLM_COST = Counter("aesa_llm_cost_usd_total", "LLM cost in USD", ["model", "stage"])
LLM_LATENCY = Histogram(
    "aesa_llm_latency_seconds",
    "LLM call latency",
    ["model"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30),
)
TTFT = Histogram(
    "aesa_time_to_first_token_seconds",
    "Time to first streamed token",
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5),
)
ACTIVE_RUNS = Gauge("aesa_active_runs", "Workflows currently executing")
PENDING_APPROVALS = Gauge("aesa_pending_approvals", "Approvals awaiting a human decision")
CONCURRENT_SESSIONS = Gauge("aesa_concurrent_sessions", "Distinct sessions with an active run")
QUEUE_DEPTH = Gauge("aesa_queue_depth", "Pending work items in the run queue")
DLQ_DEPTH = Gauge("aesa_dlq_depth", "Runs dead-lettered after repeated failures")
LLM_CACHE_HITS = Counter("aesa_llm_cache_hits_total", "Classification served from cache")
RECOVERED_RUNS = Counter("aesa_runs_recovered_total", "Runs requeued after being abandoned")
QUEUE_WAIT = Histogram(
    "aesa_queue_wait_seconds",
    "Time between run creation and the worker starting it",
    buckets=(0.1, 0.5, 1, 2, 5, 10, 30, 60, 120),
)
LIMIT_BLOCKS = Counter("aesa_limit_blocks_total", "Requests blocked by a hard limit", ["scope"])
LLM_RETRIES = Counter("aesa_llm_retries_total", "Provider retries", ["provider"])
FAULT_INJECTIONS = Counter(
    "aesa_fault_injections_total", "Faults injected by the Failure Lab", ["mode"]
)
BUDGET_ALERT = Gauge("aesa_budget_ratio", "Budget consumed ratio by alert threshold", ["threshold"])
BUDGET_RESERVATIONS = Gauge("aesa_budget_reservations", "Open budget reservations")
SSE_CONNECTIONS = Gauge("aesa_sse_connections", "SSE streams currently open")
PROVIDER_FAILURES = Counter(
    "aesa_provider_failures_total", "Provider failures that triggered fallback", ["provider"]
)
CIRCUIT_STATE = Gauge(
    "aesa_llm_circuit_open", "Circuit breaker state per provider (1 = open)", ["provider"]
)
WORKER_ACTIVE = Gauge("aesa_worker_active_runs", "Runs this worker is executing")
DB_POOL_IN_USE = Gauge("aesa_db_pool_in_use", "Database connections currently checked out")
BUDGET_SOFT_ALERT = Gauge(
    "aesa_budget_soft_alert", "1 when a budget crossed its soft threshold", ["scope"]
)


_TRACER: Any = None


def configure_tracer(tracer: Any) -> None:
    """Register the process tracer so agent code can create spans anywhere."""
    global _TRACER
    _TRACER = tracer


def get_tracer() -> Any:
    if _TRACER is not None:
        return _TRACER
    try:
        from opentelemetry import trace

        return trace.get_tracer("aesa")
    except Exception:  # noqa: BLE001 - tracing must never break a request
        return _NullTracer()


class _NullSpan:
    def set_attribute(self, *_args: Any, **_kwargs: Any) -> None: ...
    def set_attributes(self, *_args: Any, **_kwargs: Any) -> None: ...
    def add_event(self, *_args: Any, **_kwargs: Any) -> None: ...
    def record_exception(self, *_args: Any, **_kwargs: Any) -> None: ...
    def set_status(self, *_args: Any, **_kwargs: Any) -> None: ...
    def __enter__(self) -> _NullSpan:
        return self

    def __exit__(self, *_args: Any) -> None: ...


class _NullTracer:
    def start_as_current_span(self, *_args: Any, **_kwargs: Any) -> _NullSpan:
        return _NullSpan()


def span(name: str, **attributes: Any) -> Any:
    """Start a span, dropping None values so labels stay meaningful."""
    clean = {key: value for key, value in attributes.items() if value is not None}
    try:
        return get_tracer().start_as_current_span(name, attributes=clean)
    except Exception:  # noqa: BLE001
        return _NullSpan()


def setup_otel(service_name: str, endpoint: str | None) -> Any:
    """Configure OpenTelemetry tracing. Returns a tracer (a no-op when disabled)."""
    if not endpoint:
        from opentelemetry import trace

        return trace.get_tracer(service_name)
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint.rstrip('/')}/v1/traces"))
    )
    trace.set_tracer_provider(provider)
    tracer = trace.get_tracer(service_name)
    configure_tracer(tracer)
    return tracer


def instrument_fastapi(app: Any) -> None:
    try:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz,readyz,metrics")
    except Exception as exc:  # noqa: BLE001 - instrumentation is best effort
        logger.warning("FastAPI instrumentation unavailable: %s", exc)


def instrument_httpx() -> None:
    try:
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

        HTTPXClientInstrumentor().instrument()
    except Exception as exc:  # noqa: BLE001
        logger.warning("httpx instrumentation unavailable: %s", exc)


def current_trace_id() -> str | None:
    try:
        from opentelemetry import trace

        span = trace.get_current_span()
        ctx = span.get_span_context()
        if ctx and ctx.trace_id:
            return format(ctx.trace_id, "032x")
    except Exception:  # noqa: BLE001
        return None
    return None


def env_flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}
