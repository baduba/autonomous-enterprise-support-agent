from __future__ import annotations

import asyncio
import contextlib
import contextvars
import hmac
import logging
import time
import uuid
from contextlib import asynccontextmanager

from aesa_agent.orchestrator import AgentOrchestrator
from aesa_agent.providers.router import LLMRouter
from aesa_core.config import Settings, get_settings
from aesa_core.db import Database
from aesa_core.events import InMemoryEventBus, build_event_bus
from aesa_core.faults import FaultInjector
from aesa_core.governance import GovernanceStore
from aesa_core.search import build_search_index
from aesa_core.telemetry import (
    DB_POOL_IN_USE,
    DLQ_DEPTH,
    HTTP_LATENCY,
    HTTP_REQUESTS,
    QUEUE_DEPTH,
    instrument_fastapi,
    instrument_httpx,
    setup_otel,
)
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from .ratelimit import RateLimitMiddleware
from .routes import (
    admin,
    analytics,
    approvals,
    audit,
    auth,
    catalog,
    failures,
    governance,
    incidents,
    runs,
    sessions,
)
from .seed import seed_all
from .tasks import spawn  # noqa: F401 - re-exported for routes

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("aesa.api")

request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")


class ApiGateMiddleware:
    """Exige o header do BFF quando `AESA_API_GATE_SECRET` está configurado.

    O web fica atrás de um portão de credencial, mas a API é um host separado: sem
    isto, qualquer pessoa com a URL da API faz login direto e contorna o portão.
    O segredo só existe no servidor do web; o navegador nunca o vê.

    Caminhos fora de `/api/v1` (health, ready, metrics) continuam abertos — são
    usados por sonda e por coleta de métricas.
    """

    def __init__(self, app, secret: str) -> None:
        self.app = app
        self.secret = secret.encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not self.secret:
            await self.app(scope, receive, send)
            return
        if not scope.get("path", "").startswith("/api/v1"):
            await self.app(scope, receive, send)
            return
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        provided = headers.get(b"x-aesa-gate", b"")
        if not hmac.compare_digest(provided, self.secret):
            response = JSONResponse(
                status_code=401,
                content={
                    "error": {
                        "code": "api_gate_required",
                        "message": "API access requires the demo gate",
                    }
                },
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


class RequestContextMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid.uuid4())
        request_id_ctx.set(request_id)
        started = time.perf_counter()

        status_code = {"code": "500"}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status_code["code"] = str(message.get("status", 500))
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode()))
                headers.append((b"x-content-type-options", b"nosniff"))
                headers.append((b"x-frame-options", b"DENY"))
                headers.append((b"referrer-policy", b"no-referrer"))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_wrapper)
        route = scope.get("route")
        route_path = getattr(route, "path", scope.get("path", "unknown"))
        method = scope.get("method", "GET")
        elapsed = time.perf_counter() - started
        HTTP_LATENCY.labels(method=method, route=route_path).observe(elapsed)
        HTTP_REQUESTS.labels(method=method, route=route_path, status=status_code["code"]).inc()


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings: Settings = app.state.settings
    problems = settings.assert_safe_for_production()
    if problems:
        raise RuntimeError("unsafe production configuration: " + "; ".join(problems))

    app.state.db = Database(settings.database_url)
    await app.state.db.create_all()

    index = build_search_index(settings.search_backend, settings.embedding_dim)
    if settings.search_backend == "pgvector":
        try:
            async with app.state.db.session() as session:
                await index.ensure_schema(session)  # type: ignore[attr-defined]
        except Exception as exc:  # noqa: BLE001
            logger.warning("pgvector unavailable (%s); falling back to memory index", exc)
            index = build_search_index("memory", settings.embedding_dim)
    app.state.search_index = index

    app.state.redis = None
    if settings.redis_url:
        try:
            import redis.asyncio as aioredis

            client = aioredis.from_url(settings.redis_url, decode_responses=True)
            await client.ping()
            app.state.redis = client
        except Exception as exc:  # noqa: BLE001
            logger.warning("redis unavailable (%s); using in-process event bus", exc)
            app.state.redis = None
    app.state.event_bus = (
        build_event_bus(settings.redis_url) if app.state.redis is not None else InMemoryEventBus()
    )

    app.state.orchestrator = AgentOrchestrator(
        settings=settings,
        db=app.state.db,
        event_bus=app.state.event_bus,
        search_index=app.state.search_index,
        router=LLMRouter(settings),
    )
    app.state.governance = GovernanceStore(app.state.redis)
    app.state.orchestrator.governance = app.state.governance
    app.state.faults = FaultInjector(app.state.redis)
    app.state.orchestrator.faults = app.state.faults
    app.state.orchestrator.router.faults = app.state.faults
    app.state.orchestrator.bind_redis(app.state.redis)
    app.state.background_tasks = set()

    if settings.demo_mode:
        for attempt in range(6):
            try:
                async with app.state.db.session() as session:
                    report = await seed_all(session, settings, app.state.search_index)
                    logger.info("seed report: %s", report)
                break
            except Exception as exc:  # noqa: BLE001 - sandbox may still be starting
                logger.warning("seed attempt %s failed: %s", attempt + 1, exc)
                await asyncio.sleep(2)

    yield

    pending = list(app.state.background_tasks)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    await app.state.db.dispose()
    if app.state.redis is not None:
        await app.state.redis.aclose()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(
        title="AESA API",
        version="0.1.0",
        description=(
            "Autonomous Enterprise Support Agent API. Deterministic policy, human-in-the-loop "
            "approvals, hash-chained audit and real telemetry."
        ),
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.background_tasks = set()

    tracer = setup_otel(
        settings.otel_service_name, settings.otel_endpoint if settings.otel_enabled else None
    )
    app.state.tracer = tracer
    instrument_httpx()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["x-request-id"],
    )
    app.add_middleware(ApiGateMiddleware, secret=settings.api_gate_secret or "")
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(RateLimitMiddleware, settings=settings)

    api_prefix = "/api/v1"
    for module in (
        auth,
        sessions,
        runs,
        approvals,
        incidents,
        audit,
        analytics,
        catalog,
        admin,
        failures,
        governance,
    ):
        app.include_router(module.router, prefix=api_prefix)

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        detail = exc.detail
        if isinstance(detail, dict) and "error" in detail:
            body = detail
        else:
            body = {"error": {"code": f"http_{exc.status_code}", "message": str(detail)}}
        body["error"]["request_id"] = request_id_ctx.get()
        return JSONResponse(status_code=exc.status_code, content=body, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "request payload failed validation",
                    "details": exc.errors(),
                    "request_id": request_id_ctx.get(),
                }
            },
        )

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok", "service": "aesa-api"}

    @app.get("/readyz")
    async def readyz(request: Request):
        db_ok = await request.app.state.db.ping()
        return {"status": "ok" if db_ok else "degraded", "database": db_ok}

    @app.get("/metrics")
    async def metrics(request: Request):
        if not settings.metrics_enabled:
            return Response(status_code=404)
        # Refreshed at scrape time: cheap and always current.
        try:
            DB_POOL_IN_USE.set(request.app.state.db.engine.pool.checkedout())
        except Exception:  # noqa: BLE001
            DB_POOL_IN_USE.set(0)
        with contextlib.suppress(Exception):
            # Truth: durable queued runs, not the Redis wake-up list.
            async with request.app.state.db.session() as queue_session:
                queued = (
                    await queue_session.execute(
                        text("SELECT count(*) FROM workflow_runs WHERE status = 'queued'")
                    )
                ).scalar_one()
            QUEUE_DEPTH.set(int(queued))
        with contextlib.suppress(Exception):
            DLQ_DEPTH.set(await request.app.state.orchestrator.dlq.size())
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/api/v1/config")
    async def public_config():
        return {
            "version": "0.1.0",
            "demo_mode": settings.demo_mode,
            "llm_mode": settings.llm_mode,
            "llm_simulated": settings.llm_mode == "simulated",
            "locales": ["pt-BR", "en-US"],
            "approval_ttl_seconds": settings.approval_ttl_seconds,
            "max_agent_iterations": settings.max_agent_iterations,
            "budget_user_usd_month": settings.budget_user_usd_month,
        }

    instrument_fastapi(app)
    return app


app = create_app()
