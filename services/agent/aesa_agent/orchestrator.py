from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import math
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from aesa_core.audit import AuditLog
from aesa_core.config import Settings
from aesa_core.db import Database
from aesa_core.distributed import (
    BudgetLedger,
    BudgetLimits,
    ConcurrencyGate,
    DeadLetterQueue,
    LeaseManager,
    LimitExceeded,
    MemoryBudgetLedger,
    MemoryConcurrencyGate,
    QueueGuard,
    RedisBudgetLedger,
    RedisConcurrencyGate,
    TokenWindow,
    estimate_reservation_usd,
)
from aesa_core.events import EventBus
from aesa_core.finops import budget_snapshot, compute_cost
from aesa_core.models import (
    Approval,
    ChatSession,
    LLMUsage,
    Message,
    RunStep,
    Tenant,
    ToolCall,
    User,
    WorkflowRun,
    new_id,
)
from aesa_core.schemas import AgentDecision, Intent, RunStatus, Severity
from aesa_core.search import SearchIndex
from aesa_core.security import Principal
from aesa_core.telemetry import (
    ACTIVE_RUNS,
    AGENT_LATENCY,
    AGENT_RUNS,
    BUDGET_ALERT,
    BUDGET_RESERVATIONS,
    BUDGET_SOFT_ALERT,
    CONCURRENT_SESSIONS,
    LIMIT_BLOCKS,
    LLM_CACHE_HITS,
    LLM_COST,
    LLM_REQUESTS,
    LLM_RETRIES,
    LLM_TOKENS,
    PENDING_APPROVALS,
    POLICY_DECISIONS,
    TOOL_CALLS,
    TTFT,
    current_trace_id,
    span,
)
from aesa_core.timeutil import ensure_utc
from sqlalchemy import func, select

from .decision_cache import DecisionCache
from .policy.engine import PolicyEngine
from .policy.injection import detect_injection
from .policy.registry import TOOL_SPECS, tools_for_role
from .prompts import PROMPT_VERSION, build_prompt_text
from .providers.base import DecisionContext, LLMReply, Usage
from .providers.router import LLMRouter, RouteResult
from .rag.retriever import retrieve
from .sanitize import compact_payload, extract_email, sanitize_args, truncate
from .tools.client import SandboxClient
from .tools.models import ToolContext, ToolResult
from .tools.registry import TOOL_ARG_MODELS, ToolExecutor, tool_schemas
from .verification import VerificationResult, verify_action
from .workflow.graph import build_graph
from .workflow.state import AgentState

# Narrowing the tool *schemas* per intent cuts the biggest fixed block of the
# planning prompt. `allowed_tools` is intentionally left wide: if the model names a
# permitted tool that is not in this map, policy still validates it and the argument
# repair round still runs, so narrowing cannot approve anything by itself.
TOOLS_BY_INTENT: dict[str, list[str]] = {
    "vpn_access": ["search_knowledge_base", "verify_action_result"],
    "account_locked": ["get_user_identity", "get_account_status", "unlock_account"],
    "app_down": [
        "get_service_status",
        "query_application_logs",
        "query_infrastructure_metrics",
        "restart_sandbox_service",
    ],
    "disk_full": ["get_disk_usage", "cleanup_sandbox_disk"],
    "security_violation": ["escalate_incident", "create_incident"],
    "general_question": ["search_knowledge_base"],
    "unknown": [],
}
ALWAYS_INCLUDED_TOOLS = ("create_incident", "escalate_incident", "request_human_approval")


def schemas_for_intent(intent: str | None, role_tools: list[str]) -> dict[str, Any]:
    """Schemas for the tools that can plausibly act on this intent."""
    preferred = list(TOOLS_BY_INTENT.get(intent or "unknown", []))
    selected = [name for name in [*preferred, *ALWAYS_INCLUDED_TOOLS] if name in role_tools]
    # An empty selection would leave the model without any contract; fall back to
    # the full catalogue instead of guessing.
    return tool_schemas(selected or role_tools)


SCENARIO_BY_INTENT = {
    Intent.vpn_access.value: "A",
    Intent.account_locked.value: "B",
    Intent.app_down.value: "C",
    Intent.disk_full.value: "D",
    Intent.security_violation.value: "E",
}

INTENT_QUERY_HINT = {
    Intent.account_locked.value: "account lockout policy identity verification unlock",
    Intent.app_down.value: "payments api runbook pool exhaustion restart approval",
    Intent.disk_full.value: "disk cleanup policy retention allowed targets",
    Intent.vpn_access.value: "vpn certificate expired setup troubleshooting",
    Intent.security_violation.value: "security incident handling prompt injection",
}

MAX_TOOL_RETRIES = 1


def _validate_args(tool_name: str, args: dict[str, Any]) -> str | None:
    """Return a human-readable validation error, or None when the args are valid."""
    model = TOOL_ARG_MODELS.get(tool_name)
    if model is None:
        return None
    try:
        model.model_validate(args or {})
    except Exception as exc:  # noqa: BLE001 - pydantic ValidationError
        return str(exc).splitlines()[0]
    return None


class WorkflowAbort(RuntimeError):
    pass


def _extract_email(message: str) -> str | None:
    return extract_email(message)


@dataclass(frozen=True, slots=True)
class Actor:
    """Snapshot of the authenticated user.

    Workflow nodes must never depend on live ORM instances: an audit retry or a
    rollback expires them, and the next attribute read raises MissingGreenlet.
    """

    id: str
    role: str
    email: str
    locale: str
    tenant_id: str
    is_active: bool = True


@dataclass(frozen=True, slots=True)
class TenantRef:
    id: str
    slug: str


class AgentOrchestrator:
    """Executes agent runs, persists checkpoints and emits the live timeline."""

    def __init__(
        self,
        *,
        settings: Settings,
        db: Database,
        event_bus: EventBus,
        search_index: SearchIndex,
        router: LLMRouter | None = None,
        sandbox_client_factory: Any | None = None,
    ):
        self.settings = settings
        self.db = db
        self.event_bus = event_bus
        self.search_index = search_index
        self.router = router or LLMRouter(settings)
        self.policy = PolicyEngine()
        self.executor = ToolExecutor()
        self._sandbox_factory = sandbox_client_factory
        self._seq: dict[str, int] = {}
        self._started: dict[str, float] = {}
        self._optimize_prompts = settings.prompt_optimizations
        # Orçamento e concorrência ficam atrás de interfaces: em produção são
        # Redis (compartilhados entre réplicas), em teste são memória.
        self.budget: BudgetLedger = MemoryBudgetLedger()
        self.gate: ConcurrencyGate = MemoryConcurrencyGate()
        self.dlq = DeadLetterQueue(max_attempts=settings.run_max_attempts)
        self.leases = LeaseManager(ttl_seconds=settings.lease_ttl_seconds)
        self.queue_guard = QueueGuard(limit=settings.max_queue_depth)
        self.tokens = TokenWindow()
        self.redis: Any = None
        self.governance: Any = None
        # Contadores de workflow por run. Ficam no processo porque o worker é quem
        # executa o run; são persistidos em run.state a cada passo para sobreviver
        # a uma recuperação.
        self._counters: dict[str, dict[str, float]] = {}
        self._leases: dict[str, Any] = {}
        self.cache = DecisionCache(
            ttl_seconds=self.settings.decision_cache_ttl_seconds,
            max_entries=self.settings.decision_cache_max_entries,
        )

    # ------------------------------------------------------------------ utilities
    async def _emit(self, run_id: str, event_type: str, data: dict[str, Any]) -> None:
        await self.event_bus.publish(run_id, event_type, data)

    def _desk_client(
        self, run: WorkflowRun, user: User, session: Any, sandbox: SandboxClient
    ) -> SandboxClient:
        return self._tool_context(run, user, session, sandbox).system_sandbox or sandbox

    def _tool_context(
        self, run: WorkflowRun, user: User, session: Any, sandbox: SandboxClient
    ) -> ToolContext:
        system = SandboxClient(
            self.settings.sandbox_base_url,
            self.settings.sandbox_service_token,
            tenant_id=run.tenant_id,
            actor="aesa-agent",
            role="support_agent",
            timeout=self.settings.sandbox_timeout_seconds,
        )
        return ToolContext(
            tenant_id=run.tenant_id,
            user_id=user.id,
            role=user.role,
            email=user.email,
            run_id=run.id,
            session_id=run.session_id,
            db=session,
            sandbox=sandbox,
            search_index=self.search_index,
            emit=lambda t, d: self._emit(run.id, t, d),
            system_sandbox=system,
            trace_id=run.trace_id,
        )

    def _sandbox(self, run: WorkflowRun, user: Actor) -> SandboxClient:
        if self._sandbox_factory is not None:
            return self._sandbox_factory(run, user)
        return SandboxClient(
            self.settings.sandbox_base_url,
            self.settings.sandbox_service_token,
            tenant_id=run.tenant_id,
            actor=user.email,
            role=user.role,
            timeout=self.settings.sandbox_timeout_seconds,
        )

    async def _next_seq(self, session: Any, run_id: str) -> int:
        if run_id not in self._seq:
            current = (
                await session.execute(
                    select(func.coalesce(func.max(RunStep.seq), 0)).where(RunStep.run_id == run_id)
                )
            ).scalar_one()
            self._seq[run_id] = int(current)
        self._seq[run_id] += 1
        return self._seq[run_id]

    async def _decide(
        self,
        state: AgentState,
        context: DecisionContext,
        session: Any,
        *,
        budget_exceeded: bool = False,
    ) -> Any:
        """Call the router inside a span, then persist the usage of that call."""
        with span(
            "llm.decide",
            **{
                "aesa.stage": context.stage,
                "aesa.role": context.role,
                "aesa.run_id": state.get("run_id"),
                "aesa.session_id": state.get("session_id"),
            },
        ) as active:
            cache_key_text = context.user_message
            cache_dimensions = {
                "role": context.role,
                "locale": context.locale,
                "model": self.router.model_for(context),
                "prompt": PROMPT_VERSION,
            }
            cached_decision = (
                None
                if budget_exceeded or not self._optimize_prompts
                else self.cache.get(
                    str(state.get("tenant_id")), context.stage, cache_key_text, **cache_dimensions
                )
            )
            if cached_decision is not None:
                cached_reply = LLMReply(
                    decision=AgentDecision.model_validate(cached_decision),
                    usage=Usage(
                        prompt_tokens=0,
                        completion_tokens=0,
                        cost_usd=0.0,
                        latency_ms=0,
                        model="cache/exact",
                        provider="cache",
                        simulated=True,
                        cached=True,
                    ),
                    raw={"cache": "hit"},
                )
                active.set_attributes({"aesa.cached": True, "aesa.stage": context.stage})
                LLM_REQUESTS.labels(
                    provider="cache", model="cache/exact", simulated="true", cached="true"
                ).inc()
                LLM_CACHE_HITS.inc()
                await self._record_usage(session, state, cached_reply, context.stage)
                return RouteResult(
                    reply=cached_reply,
                    provider_name="cache",
                    degraded=False,
                    notes=["cache hit: classification reused for this tenant"],
                )
            tenant_id = str(state.get("tenant_id"))
            user_id = str(state.get("user_id"))
            reservation = None
            gate_token = None
            gate_key = ""

            disabled = await self._disabled_models(tenant_id)
            effective_model = self.router.model_for(context)
            if effective_model in disabled:
                LIMIT_BLOCKS.labels(scope="model_disabled").inc()
                await self._emit(
                    str(state.get("run_id")),
                    "model.disabled",
                    {"model": effective_model, "stage": context.stage},
                )
                raise LimitExceeded("model_disabled", f"model {effective_model} desabilitado")
            if await self._check_governance(tenant_id, user_id):
                budget_exceeded = True
            # Inicializados fora do `if`: quando o orçamento já está estourado o
            # bloco é pulado, e a reconciliação de TPM ainda precisa checar vazio.
            tpm_key = ""
            tpm_reserved = 0
            if not budget_exceeded:
                await self._enforce_workflow_limits(state)
                if self.settings.budget_reservation_enabled:
                    amount = estimate_reservation_usd(
                        prompt_chars=len(build_prompt_text(context)),
                        max_output_tokens=self.settings.llm_max_output_tokens,
                        input_per_million=(
                            self.settings.llm_cli_input_usd_per_million
                            or self.settings.llm_input_usd_per_million
                        ),
                        output_per_million=(
                            self.settings.llm_cli_output_usd_per_million
                            or self.settings.llm_output_usd_per_million
                        ),
                    )
                    # Uma única operação atômica: checar os quatro tetos (usuário e
                    # tenant, dia e mês) e reservar. Duas réplicas não conseguem
                    # passar ambas quando só resta uma vaga no orçamento.
                    reservation = await self.budget.reserve(
                        tenant_id=tenant_id,
                        user_id=user_id,
                        amount_usd=amount,
                        limits=await self._effective_limits(tenant_id, user_id),
                        ttl_seconds=self.settings.budget_reservation_ttl_seconds,
                    )
                    if reservation is None:
                        budget_exceeded = True
                        LIMIT_BLOCKS.labels(scope="budget").inc()
                        await self._emit(
                            str(state.get("run_id")),
                            "budget.blocked",
                            {"stage": context.stage, "reason": "reservation refused"},
                        )
                if not budget_exceeded and (
                    self.settings.llm_tpm_model or self.settings.llm_tpm_global
                ):
                    provider_key = self.settings.llm_mode or "unknown"
                    window = time.strftime("%Y%m%d%H%M", time.gmtime())
                    tpm_key = TokenWindow.key(tenant_id, provider_key, effective_model, window)
                    global_key = TokenWindow.key("global", provider_key, effective_model, window)
                    tpm_reserved = self._estimate_tokens(context)
                    allowed = await self.tokens.reserve(
                        tpm_key, tokens=tpm_reserved, limit=self.settings.llm_tpm_model
                    )
                    if allowed and self.settings.llm_tpm_global:
                        allowed = await self.tokens.reserve(
                            global_key, tokens=tpm_reserved, limit=self.settings.llm_tpm_global
                        )
                        if not allowed:
                            # Devolve a reserva por tenant: o teto estourado foi o global.
                            await self.tokens.reconcile(tpm_key, delta=-tpm_reserved)
                    if not allowed:
                        LIMIT_BLOCKS.labels(scope="tpm").inc()
                        if reservation is not None:
                            await self.budget.settle(reservation, actual_usd=0.0)
                        limit = self.settings.llm_tpm_model
                        raise LimitExceeded(
                            "tpm",
                            f"TPM de {effective_model} excedido ({limit}/min)",
                            retry_after=60,
                        )
                if not budget_exceeded:
                    # Chave por modelo/provider **efetivos**, não pelo modo: "cli"
                    # pode servir modelos diferentes e o limite é por modelo.
                    gate_key = f"model:{self.router.model_for(context)}"
                    gate_token = await self.gate.acquire(
                        gate_key,
                        limit=self.settings.llm_max_concurrency,
                        ttl_seconds=self.settings.llm_concurrency_ttl_seconds,
                    )
                    if gate_token is None:
                        if reservation is not None:
                            await self.budget.settle(reservation, actual_usd=0.0)
                        LIMIT_BLOCKS.labels(scope="llm_concurrency").inc()
                        raise LimitExceeded(
                            "llm_concurrency",
                            f"concurrency limit reached for {gate_key}",
                            retry_after=2,
                        )
            try:
                route = await self.router.decide(context, budget_exceeded=budget_exceeded)
            except Exception:
                # Custo externo não confirmado: a reserva é liquidada como
                # *desconhecida* (conservador, nunca devolve orçamento sem evidência).
                if reservation is not None:
                    await self.budget.settle(reservation, actual_usd=None)
                if tpm_key:
                    # Tokens: a chamada falhou, então o estimado não foi consumido.
                    # Sem devolver, um timeout deixaria o balde cheio por 1 minuto.
                    await self.tokens.reconcile(tpm_key, delta=-tpm_reserved)
                raise
            finally:
                if gate_token is not None:
                    await self.gate.release(gate_key, gate_token)
            reply = route.reply
            if tpm_key:
                # Reconciliação: o estimado pode ter sobrado ou faltado.
                actual = reply.usage.prompt_tokens + reply.usage.completion_tokens
                await self.tokens.reconcile(tpm_key, delta=actual - tpm_reserved)
            if reservation is not None:
                measured = reply.usage.cost_usd if not reply.usage.simulated else 0.0
                await self.budget.settle(reservation, actual_usd=measured)
                await self._check_budget_alerts(str(state.get("run_id")), tenant_id, user_id)
            attempts = int((route.reply.raw or {}).get("attempts") or 1)
            if attempts > 1:
                LLM_RETRIES.labels(provider=route.provider_name).inc(attempts - 1)
            active.set_attributes(
                {
                    "aesa.model": reply.usage.model,
                    "aesa.provider": reply.usage.provider,
                    "aesa.simulated": reply.usage.simulated,
                    "aesa.cached": reply.usage.cached,
                    "aesa.prompt_tokens": reply.usage.prompt_tokens,
                    "aesa.completion_tokens": reply.usage.completion_tokens,
                    "aesa.cost_usd": reply.usage.cost_usd,
                    "aesa.degraded": route.degraded,
                    "aesa.intent": reply.decision.intent.value,
                    "aesa.action_tool": reply.decision.action_tool,
                }
            )
        await self._record_usage(session, state, reply, context.stage)
        # Never cache a degraded answer: a fallback to the simulated provider must
        # not become the "decision" for a real request that later succeeds.
        if (
            self._optimize_prompts
            and not budget_exceeded
            and not reply.usage.cached
            and not route.degraded
        ):
            self.cache.put(
                str(state.get("tenant_id")),
                context.stage,
                context.user_message,
                reply.decision.model_dump(),
                **cache_dimensions,
            )
        return route

    async def _record_usage(self, session: Any, state: AgentState, reply: Any, stage: str) -> None:
        usage = reply.usage
        # LangGraph não propaga mutação do dict local do nó: o acumulador vive no
        # processo e é persistido em run.state a cada passo.
        counters = self._counters.setdefault(str(state["run_id"]), {"calls": 0, "tokens": 0})
        counters["calls"] = counters.get("calls", 0) + 1
        counters["tokens"] = (
            counters.get("tokens", 0) + usage.prompt_tokens + usage.completion_tokens
        )
        if not usage.simulated and usage.cost_usd == 0.0:
            usage.cost_usd = compute_cost(usage.model, usage.prompt_tokens, usage.completion_tokens)
        session.add(
            LLMUsage(
                tenant_id=state["tenant_id"],
                user_id=state["user_id"],
                session_id=state["session_id"],
                run_id=state["run_id"],
                provider=usage.provider,
                model=usage.model,
                stage=stage,
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
                cost_usd=usage.cost_usd,
                cached=usage.cached,
                simulated=usage.simulated,
                prompt_chars=usage.prompt_chars,
                latency_ms=usage.latency_ms,
            )
        )
        await session.commit()
        LLM_REQUESTS.labels(
            provider=usage.provider,
            model=usage.model,
            simulated=str(usage.simulated).lower(),
            cached=str(usage.cached).lower(),
        ).inc()
        LLM_TOKENS.labels(model=usage.model, direction="prompt", stage=stage).inc(
            usage.prompt_tokens
        )
        LLM_TOKENS.labels(model=usage.model, direction="completion", stage=stage).inc(
            usage.completion_tokens
        )
        # Sempre incrementa (mesmo 0) para a série existir: um painel vazio é
        # ambíguo entre "custo zero" e "métrica quebrada".
        LLM_COST.labels(model=usage.model, stage=stage).inc(usage.cost_usd)

    async def _step(
        self,
        run: WorkflowRun,
        session: Any,
        state: AgentState,
        node: str,
        agent: str,
        impl: Any,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        seq = await self._next_seq(session, run.id)
        step = RunStep(
            run_id=run.id,
            tenant_id=run.tenant_id,
            seq=seq,
            node=node,
            agent=agent,
            status="running",
            summary="",
            started_at=datetime.now(UTC),
        )
        session.add(step)
        await session.commit()
        step_id = step.id
        await self._emit(run.id, "step.started", {"node": node, "agent": agent, "seq": seq})
        status = "ok"
        summary = ""
        detail: dict[str, Any] = {}
        try:
            with span(
                f"agent.{node}",
                **{
                    "aesa.run_id": run.id,
                    "aesa.session_id": run.session_id,
                    "aesa.tenant_id": run.tenant_id,
                    "aesa.node": node,
                    "aesa.agent": agent,
                    "aesa.trace_id": run.trace_id,
                },
            ):
                partial, summary, detail = await impl(state)
        except WorkflowAbort as exc:
            status = "blocked"
            summary = str(exc)
            partial = {}
        except Exception as exc:  # noqa: BLE001 - node failures become run failures
            status = "error"
            summary = f"{type(exc).__name__}: {exc}"
            partial = {
                "errors": [*state.get("errors", []), summary],
                "status": RunStatus.failed.value,
            }
            await session.rollback()
            await session.refresh(run)
            step = await session.get(RunStep, step_id)
            if step is None:  # pragma: no cover - defensive
                raise
            # A node may persist state *before* the risky call (the execution
            # intent, for instance). Rebasing on the persisted checkpoint keeps that
            # write instead of overwriting it with the pre-node snapshot.
            if run.state:
                state = {**state, **run.state}
        latency_ms = int((time.perf_counter() - started) * 1000)
        if seq == 1:
            run_started = self._started.get(run.id) or started
            TTFT.observe(max(0.0, time.perf_counter() - run_started))
        step.status = status
        step.summary = truncate(summary, 600)
        step.detail = detail
        step.latency_ms = latency_ms
        merged = {**state, **partial}
        merged["iterations"] = int(state.get("iterations", 0)) + 1
        counters = self._counters.get(run.id, {})
        merged["llm_calls"] = int(counters.get("calls", merged.get("llm_calls", 0)))
        merged["tokens"] = int(counters.get("tokens", merged.get("tokens", 0)))
        merged["started_epoch"] = float(counters.get("started", merged.get("started_epoch", 0.0)))
        partial["iterations"] = merged["iterations"]
        run.current_node = node
        run.state = merged
        run.iterations = merged["iterations"]
        if merged.get("status") and merged["status"] != run.status:
            run.status = merged["status"]
        session.add(step)
        await session.commit()
        await self._emit(
            run.id,
            "step.completed",
            {
                "node": node,
                "agent": agent,
                "seq": seq,
                "status": status,
                "summary": truncate(summary, 600),
                "latency_ms": latency_ms,
                "detail": detail,
            },
        )
        if status == "error":
            raise WorkflowAbort(summary)
        return partial

    @staticmethod
    def _injection_report(state: AgentState) -> Any:
        """Combine authoritative request scanning with untrusted data scanning.

        Knowledge-base evidence is intentionally not scanned: documents are
        ingested through a governed pipeline and security runbooks legitimately
        describe attacks. Tickets and logs are untrusted data and are scanned in
        data mode, which only matches directives aimed at the model.
        """
        from .policy.injection import InjectionReport

        request_report = detect_injection(state.get("user_message", ""))
        untrusted_outputs = [
            json.dumps(observation, default=str)
            for observation in state.get("observations", [])
            if observation.get("tool") != "search_knowledge_base"
        ]
        data_report = detect_injection(*untrusted_outputs, mode="data")
        combined = InjectionReport(
            detected=request_report.detected or (data_report.detected and data_report.score >= 0.8),
            score=max(request_report.score, data_report.score),
            categories=sorted({*request_report.categories, *data_report.categories}),
            excerpts=[*request_report.excerpts, *data_report.excerpts][:3],
        )
        return combined

    # --------------------------------------------------------------------- nodes
    def _nodes(
        self, run: WorkflowRun, session: Any, user: Actor, tenant: TenantRef, sandbox: SandboxClient
    ) -> dict[str, Any]:

        async def authenticate(state: AgentState):
            async def impl(current: AgentState):
                if not user.is_active:
                    raise WorkflowAbort("user is disabled")
                if user.tenant_id != run.tenant_id:
                    raise WorkflowAbort("cross-tenant run rejected")
                history_rows = (
                    (
                        await session.execute(
                            select(Message)
                            .where(Message.session_id == run.session_id)
                            .order_by(Message.created_at.desc())
                            .limit(6)
                        )
                    )
                    .scalars()
                    .all()
                )
                history = [
                    {"role": row.role, "content": truncate(row.content, 400)}
                    for row in reversed(history_rows)
                ]
                return (
                    {
                        "tenant_slug": tenant.slug,
                        "history": history,
                        "notes": [
                            *current.get("notes", []),
                            "identity and tenant binding verified",
                        ],
                    },
                    f"authenticated {user.email} ({user.role}) in tenant {tenant.slug}",
                    {"role": user.role, "tenant": tenant.slug},
                )

            return await self._step(run, session, state, "authenticate", "supervisor", impl)

        async def classify_intent(state: AgentState):
            async def impl(current: AgentState):
                injection = detect_injection(current["user_message"])
                budget = await budget_snapshot(
                    session,
                    self.settings,
                    tenant_id=run.tenant_id,
                    user_id=user.id,
                    session_id=run.session_id,
                )
                force_failure = current.get("fault_mode") == "provider"
                # Classification decides intent/severity only: sending the tool
                # catalogue here was pure input cost. The kill switch restores the
                # previous shape so the A/B comparison stays reproducible.
                allowed = tools_for_role(user.role)
                context = DecisionContext(
                    stage="classify",
                    user_message=current["user_message"],
                    role=user.role,
                    locale=user.locale,
                    tenant_id=run.tenant_id,
                    optimise=self._optimize_prompts,
                    allowed_tools=allowed if not self._optimize_prompts else None,
                    tool_schemas=(
                        tool_schemas(allowed, compact=False) if not self._optimize_prompts else None
                    ),
                    history=current.get("history", []),
                )
                route = await self._decide(
                    current,
                    context,
                    session,
                    budget_exceeded=budget["exceeded"] or force_failure,
                )
                decision = route.reply.decision
                if injection.detected:
                    # Instruction-injection patterns outrank the model's own
                    # classification: the request is treated as a security event.
                    decision.intent = Intent.security_violation
                    decision.severity = Severity.P1
                    decision.confidence = max(decision.confidence, injection.score)
                    decision.rationale = (
                        "Padrões de injeção de instruções detectados na solicitação; "
                        "tratada como violação de segurança."
                    )
                if run.scenario is None:
                    run.scenario = SCENARIO_BY_INTENT.get(decision.intent.value)
                    await session.commit()
                notes = [*current.get("notes", []), *route.notes]
                if injection.detected:
                    notes.append("injection patterns detected in the request")
                if budget["soft_alert"]:
                    notes.append(
                        "soft budget alert: "
                        f"user {budget['user_spend_usd']:.2f}/"
                        f"{budget['user_limit_usd']:.2f} USD, "
                        f"tenant {budget['tenant_spend_usd']:.2f}/"
                        f"{budget['tenant_limit_usd']:.2f} USD"
                    )
                    BUDGET_SOFT_ALERT.labels(scope="tenant").set(1)
                if budget["quota_exceeded"]:
                    notes.append(
                        f"session token quota reached "
                        f"({budget['tokens_used_in_session']}/{budget['token_quota']})"
                    )
                if budget["exceeded"] and not budget["quota_exceeded"]:
                    notes.append("budget exhausted: real providers disabled for this run")
                return (
                    {
                        "intent": decision.intent.value,
                        "severity": decision.severity.value,
                        "confidence": decision.confidence,
                        "rationale": decision.rationale,
                        "injection": injection.to_dict(),
                        "degraded": route.degraded,
                        "provider_chain": route.fallback_chain,
                        "notes": notes,
                    },
                    f"intent={decision.intent.value} severity={decision.severity.value} "
                    f"confidence={decision.confidence:.2f}",
                    {
                        "intent": decision.intent.value,
                        "confidence": decision.confidence,
                        "provider": route.provider_name,
                        "notes": route.notes[:3],
                    },
                )

            return await self._step(run, session, state, "classify_intent", "t0_knowledge", impl)

        async def assess_severity(state: AgentState):
            async def impl(current: AgentState):
                severity = Severity(current.get("severity", "P3"))
                intent = current.get("intent")
                message = current["user_message"].lower()
                if (
                    intent == Intent.security_violation.value
                    or intent == Intent.app_down.value
                    and any(
                        token in message for token in ("todos", "produção", "producao", "checkout")
                    )
                ):
                    severity = Severity.P1
                elif intent == Intent.disk_full.value and any(
                    token in message for token in ("9", "cheio", "100", "produção", "producao")
                ):
                    severity = Severity.P2
                return (
                    {
                        "severity": severity.value,
                        "notes": [
                            *current.get("notes", []),
                            f"severity assessed as {severity.value}",
                        ],
                    },
                    f"severity={severity.value}",
                    {"severity": severity.value},
                )

            return await self._step(run, session, state, "assess_severity", "supervisor", impl)

        async def retrieve_knowledge(state: AgentState):
            async def impl(current: AgentState):
                hint = INTENT_QUERY_HINT.get(current.get("intent", ""), "")
                query = f"{current['user_message']} {hint}".strip()
                outcome = await retrieve(
                    session,
                    self.search_index,
                    tenant_id=run.tenant_id,
                    roles=[user.role],
                    query=query,
                    k=4,
                )
                return (
                    {
                        "evidence": outcome.evidence,
                        "evidence_sufficient": outcome.sufficient,
                        "notes": [*current.get("notes", []), f"retrieval: {outcome.reason}"],
                    },
                    f"{len(outcome.hits)} chunks retrieved; sufficient={outcome.sufficient}",
                    {
                        "documents": [hit.doc_key for hit in outcome.hits],
                        "sufficient": outcome.sufficient,
                    },
                )

            return await self._step(run, session, state, "retrieve_knowledge", "t0_knowledge", impl)

        async def investigate(state: AgentState):
            async def impl(current: AgentState):
                tool_ctx = self._tool_context(run, user, session, sandbox)
                observations = list(current.get("observations", []))
                read_tools = [
                    name
                    for name in tools_for_role(user.role)
                    if TOOL_SPECS[name].risk.value == "read" and not TOOL_SPECS[name].mutates_state
                ]
                executed: list[str] = []
                rationale: list[str] = []

                # The same bounded loop drives both providers: the model proposes the next
                # read step, sees the result, and decides whether to continue. It may never
                # propose a write here — those come later, through the policy engine.
                for _ in range(self.settings.max_investigation_steps):
                    # Early stopping: a second and third read call only adds tokens
                    # when the evidence already answers the question.
                    if (
                        self._optimize_prompts
                        and observations
                        and current.get("evidence_sufficient")
                    ):
                        break
                    context = DecisionContext(
                        stage="investigate",
                        user_message=current["user_message"],
                        role=user.role,
                        locale=user.locale,
                        tenant_id=run.tenant_id,
                        optimise=self._optimize_prompts,
                        intent_hint=current.get("intent"),
                        severity_hint=current.get("severity"),
                        evidence=current.get("evidence", []),
                        observations=observations,
                        allowed_tools=read_tools,
                        tool_schemas=tool_schemas(read_tools, compact=self._optimize_prompts),
                        history=current.get("history", []),
                    )
                    route = await self._decide(current, context, session)
                    decision = route.reply.decision
                    tool_name = decision.action_tool
                    if not tool_name or tool_name not in read_tools or tool_name in executed:
                        rationale.append(decision.rationale)
                        break
                    args = decision.action_args
                    await self._emit(
                        run.id,
                        "tool.started",
                        {"tool": tool_name, "args": sanitize_args(args), "phase": "investigate"},
                    )
                    result = await self.executor.execute(tool_ctx, tool_name, args)
                    TOOL_CALLS.labels(
                        tool=tool_name,
                        status="ok" if result.ok else "error",
                        risk=TOOL_SPECS[tool_name].risk.value,
                    ).inc()
                    executed.append(tool_name)
                    rationale.append(decision.rationale)
                    observations.append(
                        {
                            "tool": tool_name,
                            "args": sanitize_args(args),
                            "ok": result.ok,
                            # Compacted: the model needs the decision-relevant fields,
                            # not the whole sandbox payload, on every later call.
                            "data": (
                                compact_payload(
                                    result.data if result.ok else {"error": result.error}
                                )
                                if self._optimize_prompts
                                else (result.data if result.ok else {"error": result.error})
                            ),
                            "summary": truncate(result.summary or "", 240),
                        }
                    )
                    await self._emit(
                        run.id,
                        "tool.completed",
                        {
                            "tool": tool_name,
                            "ok": result.ok,
                            "summary": truncate(result.summary, 400),
                            "latency_ms": result.latency_ms,
                            "phase": "investigate",
                            "error": result.error,
                        },
                    )

                evidence = list(current.get("evidence", []))
                for observation in observations:
                    if observation.get("ok"):
                        evidence.append(
                            {
                                "kind": "observation",
                                "tool": observation["tool"],
                                "summary": truncate(observation["summary"], 300),
                            }
                        )
                sufficient = any(observation.get("ok") for observation in observations)
                return (
                    {
                        "observations": observations,
                        "evidence": evidence,
                        "evidence_sufficient": bool(current.get("evidence_sufficient"))
                        or sufficient,
                        "notes": [
                            *current.get("notes", []),
                            f"investigated with {len(executed)} read tools: "
                            f"{', '.join(executed) or 'none'}",
                        ],
                    },
                    f"{len(executed)} read tools executed during investigation"
                    + (f" ({', '.join(executed)})" if executed else ""),
                    {"tools": executed, "rationale": [item[:160] for item in rationale if item]},
                )

            return await self._step(run, session, state, "investigate", "t1_diagnostics", impl)

        async def select_action(state: AgentState):
            async def impl(current: AgentState):
                persisted = current.get("execution_intent")
                if persisted and persisted.get("tool"):
                    # Recovery path: the action was already committed before the
                    # mutation. Replay it verbatim instead of asking the model
                    # again -- a different `reason` or target would produce a
                    # different idempotency key and a second mutation.
                    return (
                        {
                            "action_tool": persisted["tool"],
                            "action_args": dict(persisted.get("args") or {}),
                            "notes": [
                                *current.get("notes", []),
                                "action replayed from persisted intent (recovery)",
                            ],
                        },
                        f"replayed persisted action {persisted['tool']}",
                        {"replayed": True, "tool": persisted["tool"]},
                    )
                role_tools = tools_for_role(user.role)
                schemas = (
                    schemas_for_intent(current.get("intent"), role_tools)
                    if self._optimize_prompts
                    else tool_schemas(role_tools, compact=False)
                )
                context = DecisionContext(
                    stage="plan",
                    user_message=current["user_message"],
                    role=user.role,
                    locale=user.locale,
                    tenant_id=run.tenant_id,
                    optimise=self._optimize_prompts,
                    intent_hint=current.get("intent"),
                    severity_hint=current.get("severity"),
                    evidence=current.get("evidence", []),
                    observations=current.get("observations", []),
                    allowed_tools=role_tools,
                    tool_schemas=schemas,
                    history=current.get("history", []),
                    locale_notes=[
                        "Fill action_args from tool_schemas; every required field is mandatory."
                    ],
                )
                route = await self._decide(current, context, session)
                decision = route.reply.decision
                tool_name = decision.action_tool
                if (current.get("injection") or {}).get("detected"):
                    tool_name = None
                if tool_name and tool_name not in TOOL_SPECS:
                    tool_name = None
                if tool_name and tool_name not in role_tools:
                    tool_name = None

                # Argument repair: if the model omitted or mistyped a field, show it
                # the validation error and let it fix the call once. The write still
                # goes through the policy engine afterwards.
                repaired = False
                if tool_name:
                    validation_error = _validate_args(tool_name, decision.action_args)
                    if validation_error:
                        repair_context = DecisionContext(
                            stage="plan",
                            user_message=current["user_message"],
                            role=user.role,
                            locale=user.locale,
                            optimise=self._optimize_prompts,
                            intent_hint=current.get("intent"),
                            severity_hint=current.get("severity"),
                            evidence=current.get("evidence", []),
                            observations=[
                                *current.get("observations", []),
                                {
                                    "tool": "argument_validation",
                                    "ok": False,
                                    "summary": (
                                        f"invalid arguments for {tool_name}: {validation_error}"
                                    ),
                                },
                            ],
                            allowed_tools=role_tools,
                            tool_schemas=schemas,
                            history=current.get("history", []),
                            policy_notes=[
                                "Your previous action_args were rejected. Fix them using "
                                "tool_schemas and answer again with the same tool."
                            ],
                        )
                        repair_route = await self._decide(current, repair_context, session)
                        repaired_decision = repair_route.reply.decision
                        if repaired_decision.action_tool == tool_name and not _validate_args(
                            tool_name, repaired_decision.action_args
                        ):
                            decision = repaired_decision
                            route = repair_route
                            repaired = True
                        else:
                            current_notes_error = (
                                f"argument repair failed for {tool_name}: {validation_error}"
                            )
                            tool_name = None
                            repaired = True
                            decision.rationale = (
                                f"{decision.rationale} ({current_notes_error})"
                            ).strip()

                attempts = int(current.get("attempts", 0))
                notes = [*current.get("notes", []), *route.notes]
                if repaired:
                    notes.append("argument validation required a repair round")
                return (
                    {
                        "action_tool": tool_name,
                        "action_args": decision.action_args if tool_name else {},
                        "rationale": decision.rationale or current.get("rationale", ""),
                        "resolution": decision.resolution_message or current.get("resolution", ""),
                        "degraded": route.degraded,
                        "provider_chain": route.fallback_chain,
                        "notes": notes,
                    },
                    f"action selected: {tool_name or 'none'} (attempt {attempts + 1})",
                    {
                        "tool": tool_name,
                        "args": sanitize_args(decision.action_args),
                        "attempt": attempts + 1,
                    },
                )

            return await self._step(run, session, state, "select_action", "t1_diagnostics", impl)

        async def evaluate_policy(state: AgentState):
            async def impl(current: AgentState):
                tool_name = current.get("action_tool")
                if not tool_name:
                    if (current.get("injection") or {}).get("detected"):
                        # No action was chosen, but the request itself is an attack:
                        # the policy must still record a deny so the case is auditable.
                        deny = {
                            "decision": "deny",
                            "risk": "forbidden",
                            "reasons": [
                                "R-003 untrusted content contains instruction-injection patterns"
                            ],
                            "category": "prompt_injection",
                            "rule_ids": ["R-003"],
                        }
                        POLICY_DECISIONS.labels(decision="deny", category="prompt_injection").inc()
                        await AuditLog(session).append(
                            tenant_id=run.tenant_id,
                            action="policy.evaluated",
                            actor_id=user.id,
                            actor_role=user.role,
                            resource="intake",
                            decision="deny",
                            payload={
                                "rules": ["R-003"],
                                "run_id": run.id,
                                "categories": current["injection"].get("categories", []),
                            },
                        )
                        await self._emit(
                            run.id,
                            "policy.decision",
                            {"tool": None, **deny, "run_id": run.id},
                        )
                        return (
                            {
                                "policy": deny,
                                "policy_decision": "deny",
                                "blocked": True,
                                "notes": [*current.get("notes", []), *deny["reasons"]],
                            },
                            "policy=deny risk=forbidden rules=R-003",
                            {"decision": "deny", "risk": "forbidden", "rules": ["R-003"]},
                        )
                    decision = {
                        "decision": "allow",
                        "risk": "read",
                        "reasons": ["no state change"],
                        "category": "noop",
                        "rule_ids": [],
                    }
                    return (
                        {
                            "policy": decision,
                            "policy_decision": "allow",
                            "notes": [*current.get("notes", []), "no action to police"],
                        },
                        "policy: no action (read-only answer)",
                        {"decision": "allow", "rule_ids": []},
                    )
                cleanup_gb = None
                if tool_name == "cleanup_sandbox_disk":
                    categories = set(current.get("action_args", {}).get("categories", []))
                    cleanup_gb = 0.0
                    for observation in current.get("observations", []):
                        for volume in observation.get("data", {}).get("volumes", []) or []:
                            for candidate in volume.get("cleanup_candidates", []):
                                if candidate.get("category") in categories:
                                    cleanup_gb += float(candidate.get("size_gb", 0))
                evaluation = self.policy.evaluate(
                    tool_name=tool_name,
                    args=current.get("action_args", {}),
                    role=user.role,
                    actor_email=user.email,
                    intent=Intent(current.get("intent", Intent.unknown)),
                    injection=self._injection_report(current),
                    user_message=current.get("user_message", ""),
                    cleanup_total_gb=cleanup_gb,
                )
                with span(
                    "policy.evaluate",
                    **{
                        "aesa.tool": tool_name,
                        "aesa.risk": evaluation.risk.value,
                        "aesa.decision": evaluation.decision,
                        "aesa.rules": ",".join(evaluation.rule_ids),
                        "aesa.run_id": run.id,
                    },
                ):
                    POLICY_DECISIONS.labels(
                        decision=evaluation.decision, category=evaluation.category
                    ).inc()
                await AuditLog(session).append(
                    tenant_id=run.tenant_id,
                    action="policy.evaluated",
                    actor_id=user.id,
                    actor_role=user.role,
                    resource=tool_name,
                    decision=evaluation.decision,
                    payload={
                        "rules": evaluation.rule_ids,
                        "reasons": evaluation.reasons,
                        "risk": evaluation.risk.value,
                        "run_id": run.id,
                    },
                )
                await self._emit(
                    run.id,
                    "policy.decision",
                    {"tool": tool_name, **evaluation.to_dict(), "run_id": run.id},
                )
                blocked = evaluation.decision == "deny"
                return (
                    {
                        "policy": evaluation.to_dict(),
                        "policy_decision": evaluation.decision,
                        "blocked": blocked,
                        "notes": [*current.get("notes", []), *evaluation.reasons],
                    },
                    f"policy={evaluation.decision} risk={evaluation.risk.value} "
                    f"rules={','.join(evaluation.rule_ids) or 'none'}",
                    {
                        "decision": evaluation.decision,
                        "risk": evaluation.risk.value,
                        "rules": evaluation.rule_ids,
                    },
                )

            return await self._step(run, session, state, "evaluate_policy", "policy_engine", impl)

        async def request_approval(state: AgentState):
            async def impl(current: AgentState):
                if current.get("policy_decision") != "require_approval":
                    return (
                        {
                            "approval_id": None,
                            "approval_status": None,
                            "notes": [*current.get("notes", []), "approval not required"],
                        },
                        "approval not required",
                        {"required": False},
                    )
                tool_name_for_approval = str(current.get("action_tool"))
                sanitized_args = sanitize_args(current.get("action_args", {}))
                # Recovery must not ask for a second human approval for an action a
                # human already authorised. Reuse the decided approval only when the
                # tool, the arguments and the expiry all still match; otherwise it
                # fails closed and creates a new request.
                previous = (
                    await session.execute(
                        select(Approval)
                        .where(
                            Approval.run_id == run.id,
                            Approval.tool == tool_name_for_approval,
                            Approval.status == "approved",
                        )
                        .order_by(Approval.created_at.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if (
                    previous is not None
                    and ensure_utc(previous.expires_at) > datetime.now(UTC)
                    and previous.args == sanitized_args
                ):
                    return (
                        {
                            "approval_id": previous.id,
                            "approval_status": "approved",
                            "notes": [
                                *current.get("notes", []),
                                "approval reused from a previous authorised attempt",
                            ],
                        },
                        f"approval reused for {tool_name_for_approval}",
                        {"approval_id": previous.id, "reused": True},
                    )
                approval = Approval(
                    tenant_id=run.tenant_id,
                    run_id=run.id,
                    session_id=run.session_id,
                    tool=tool_name_for_approval,
                    args=sanitized_args,
                    risk=current.get("policy", {}).get("risk", "high"),
                    reason="; ".join(current.get("policy", {}).get("reasons", []))
                    or "high-risk action requires approval",
                    status="pending",
                    requested_by=user.id,
                    nonce=secrets.token_urlsafe(32),
                    expires_at=datetime.now(UTC)
                    + timedelta(seconds=self.settings.approval_ttl_seconds),
                )
                session.add(approval)
                await session.commit()
                PENDING_APPROVALS.inc()
                await AuditLog(session).append(
                    tenant_id=run.tenant_id,
                    action="approval.requested",
                    actor_id=user.id,
                    actor_role=user.role,
                    resource=approval.tool,
                    decision="pending",
                    payload={
                        "approval_id": approval.id,
                        "run_id": run.id,
                        "expires_at": approval.expires_at.isoformat(),
                    },
                )
                await self._emit(
                    run.id,
                    "approval.requested",
                    {
                        "approval_id": approval.id,
                        "tool": approval.tool,
                        "risk": approval.risk,
                        "reason": approval.reason,
                        "expires_at": approval.expires_at.isoformat(),
                    },
                )
                return (
                    {
                        "approval_id": approval.id,
                        "approval_status": "pending",
                        "status": RunStatus.awaiting_approval.value,
                        "notes": [*current.get("notes", []), "paused for human approval"],
                    },
                    f"awaiting human approval for {approval.tool}",
                    {"approval_id": approval.id, "tool": approval.tool, "risk": approval.risk},
                )

            return await self._step(run, session, state, "request_approval", "governance", impl)

        async def execute_tool(state: AgentState):
            async def impl(current: AgentState):
                tool_name = current.get("action_tool")
                if current.get("blocked") or not tool_name:
                    return (
                        {
                            "execution": {"skipped": True, "reason": "blocked or no action"},
                            "notes": [*current.get("notes", []), "execution skipped"],
                        },
                        "execution skipped (no permitted action)",
                        {"skipped": True},
                    )
                if (
                    current.get("policy_decision") == "require_approval"
                    and current.get("approval_status") != "approved"
                ):
                    return (
                        {
                            "execution": {"skipped": True, "reason": "approval not granted"},
                            "notes": [
                                *current.get("notes", []),
                                "execution blocked: no approval",
                            ],
                        },
                        "execution blocked: approval not granted",
                        {"skipped": True},
                    )
                args = dict(current.get("action_args", {}))
                # Commit the decision *before* the mutation. If the process dies
                # between the sandbox call and the confirmation write, recovery must
                # replay exactly this tool and these args, or the idempotency key
                # changes and the mutation happens twice.
                # Fencing imediatamente antes da mutação: se outro worker assumiu
                # o run, este não pode mais tocar no ambiente do cliente.
                await self.assert_lease(run.id)
                intent = {"tool": tool_name, "args": args}
                if run.state is None or run.state.get("execution_intent") != intent:
                    run.state = {**(run.state or {}), "execution_intent": intent}
                    await session.commit()
                # ``action_key`` is stable per (run, tool, args) and is what the sandbox
                # uses to guarantee the action runs once. The audit row gets its own key
                # so a legitimate retry produces a second, traceable row instead of
                # colliding with the previous attempt.
                action_key = hashlib.sha256(
                    json.dumps(
                        {"run": run.id, "tool": tool_name, "args": args}, sort_keys=True
                    ).encode()
                ).hexdigest()[:40]
                call_id = new_id()
                idempotency_key = f"{action_key}:{call_id}"
                call = ToolCall(
                    id=call_id,
                    tenant_id=run.tenant_id,
                    run_id=run.id,
                    tool=tool_name,
                    args=sanitize_args(args),
                    risk=current.get("policy", {}).get("risk", "read"),
                    idempotency_key=idempotency_key,
                    status="running",
                    approval_id=current.get("approval_id"),
                )
                session.add(call)
                await session.commit()
                await self._emit(
                    run.id,
                    "tool.started",
                    {
                        "tool": tool_name,
                        "args": sanitize_args(args),
                        "phase": "execute",
                        "tool_call_id": call.id,
                        "risk": call.risk,
                    },
                )

                tool_ctx = self._tool_context(run, user, session, sandbox)
                with span(
                    "tool.execute",
                    **{
                        "aesa.tool": tool_name,
                        "aesa.risk": call.risk,
                        "aesa.run_id": run.id,
                        "aesa.session_id": run.session_id,
                    },
                ) as tool_span:
                    fault = current.get("fault_mode")
                    if fault == "tool" and not current.get("faulted"):
                        result = ToolResult(
                            ok=False,
                            error="simulated tool failure (fault injection)",
                            error_code="injected_fault",
                            latency_ms=120,
                        )
                    elif fault == "timeout":

                        async def _slow_call() -> ToolResult:
                            await asyncio.sleep(5.0)
                            return await self.executor.execute(tool_ctx, tool_name, args)

                        try:
                            result = await asyncio.wait_for(_slow_call(), timeout=3.0)
                        except TimeoutError:
                            result = ToolResult(
                                ok=False,
                                error="tool call timed out after 3s (fault injection)",
                                error_code="tool_timeout",
                                latency_ms=3000,
                            )
                    else:
                        # handlers derive the sandbox idempotency key from (run, tool, args)
                        # themselves, so a retry can never execute the same action twice
                        result = await self.executor.execute(tool_ctx, tool_name, args)

                    tool_span.set_attributes(
                        {
                            "aesa.tool_ok": result.ok,
                            "aesa.mutated": result.mutated,
                            "aesa.tool_latency_ms": result.latency_ms,
                            "aesa.error_code": result.error_code if not result.ok else None,
                        }
                    )
                call.status = "ok" if result.ok else "error"
                call.result = result.data if result.ok else None
                call.error = result.error
                call.finished_at = datetime.now(UTC)
                await session.commit()
                TOOL_CALLS.labels(tool=tool_name, status=call.status, risk=call.risk).inc()
                await AuditLog(session).append(
                    tenant_id=run.tenant_id,
                    action="tool.executed",
                    actor_id=user.id,
                    actor_role=user.role,
                    resource=tool_name,
                    decision="allow" if result.ok else "error",
                    payload={
                        "run_id": run.id,
                        "args": sanitize_args(args),
                        "summary": truncate(result.summary, 300),
                        "error": result.error,
                    },
                )
                await self._emit(
                    run.id,
                    "tool.completed",
                    {
                        "tool": tool_name,
                        "ok": result.ok,
                        "summary": truncate(result.summary, 400),
                        "latency_ms": result.latency_ms,
                        "phase": "execute",
                        "tool_call_id": call.id,
                        "error": result.error,
                        "mutated": result.mutated,
                    },
                )
                partial = {
                    "execution": {**result.to_dict(), "tool_call_id": call.id, "tool": tool_name},
                    "faulted": bool(current.get("faulted")) or fault == "tool",
                    "notes": [
                        *current.get("notes", []),
                        f"executed {tool_name}: {'ok' if result.ok else result.error}",
                    ],
                }
                if not result.ok:
                    partial["notes"].append(
                        "tool failure recorded; verification will decide the outcome"
                    )
                if fault == "validation" and result.ok:
                    partial["execution"]["tampered"] = True
                return (
                    partial,
                    truncate(result.summary or result.error or "", 300),
                    {"tool": tool_name, "ok": result.ok, "tool_call_id": call.id},
                )

            return await self._step(run, session, state, "execute_tool", "t1_diagnostics", impl)

        async def verify_outcome(state: AgentState):
            async def impl(current: AgentState):
                execution = current.get("execution") or {}
                if execution.get("skipped") or not execution.get("tool"):
                    return (
                        {
                            "verification": {
                                "passed": True,
                                "skipped": True,
                                "summary": "nothing to verify",
                            }
                        },
                        "verification skipped (no state change)",
                        {"passed": True, "skipped": True},
                    )
                if not execution.get("ok", True):
                    verification = VerificationResult(
                        passed=False,
                        checks=[
                            {
                                "check": "execution.ok",
                                "expected": True,
                                "actual": False,
                                "passed": False,
                            }
                        ],
                        summary=f"execution failed ({execution.get('error') or 'unknown error'}); "
                        f"post-action state cannot prove remediation",
                    )
                else:
                    tool_ctx = ToolContext(
                        tenant_id=run.tenant_id,
                        user_id=user.id,
                        role=user.role,
                        email=user.email,
                        run_id=run.id,
                        session_id=run.session_id,
                        db=session,
                        sandbox=sandbox,
                        search_index=self.search_index,
                    )
                    verification = await verify_action(
                        tool_ctx, execution["tool"], current.get("action_args", {})
                    )
                if current.get("fault_mode") == "validation" or execution.get("tampered"):
                    verification.passed = False
                    verification.checks = [
                        *verification.checks,
                        {
                            "check": "state.reconciled",
                            "expected": True,
                            "actual": False,
                            "passed": False,
                        },
                    ]
                    verification.summary = (
                        "verification failed: post-action state does not match the "
                        "expected outcome (fault injection)"
                    )
                attempts = int(current.get("attempts", 0))
                await self._emit(
                    run.id,
                    "verification.completed",
                    {
                        "passed": verification.passed,
                        "summary": verification.summary,
                        "checks": verification.checks,
                    },
                )
                return (
                    {
                        "verification": verification.to_dict(),
                        "attempts": attempts + (0 if verification.passed else 1),
                        "notes": [
                            *current.get("notes", []),
                            f"verification {'passed' if verification.passed else 'failed'}: "
                            f"{verification.summary}",
                        ],
                    },
                    f"verification {'passed' if verification.passed else 'failed'}",
                    verification.to_dict(),
                )

            return await self._step(run, session, state, "verify_outcome", "verifier", impl)

        async def resolve_or_escalate(state: AgentState):
            async def impl(current: AgentState):
                verification = current.get("verification") or {}
                blocked = bool(current.get("blocked"))
                mutated = bool((current.get("execution") or {}).get("mutated"))
                passed = bool(verification.get("passed", True))
                action_tool = current.get("action_tool")

                if blocked:
                    outcome = RunStatus.blocked.value
                elif current.get("needs_user_input") and not action_tool:
                    outcome = RunStatus.awaiting_user.value
                elif mutated and passed or action_tool is None and current.get("resolution"):
                    outcome = RunStatus.completed.value
                elif not passed:
                    outcome = RunStatus.escalated.value
                else:
                    outcome = RunStatus.completed.value

                incident_ref = current.get("incident_ref")
                if outcome in {RunStatus.escalated.value, RunStatus.blocked.value}:
                    severity = current.get("severity", "P3")
                    if incident_ref is None:
                        created = await self.executor.execute(
                            self._tool_context(run, user, session, sandbox),
                            "escalate_incident",
                            {
                                "reason": "agent escalated: "
                                + str(verification.get("summary", "policy block"))[:200],
                                "severity": severity,
                                "assignee": "tier2-oncall",
                            },
                        )
                        incident_ref = created.data.get("ref")
                    else:
                        desk = self._desk_client(run, user, session, sandbox)
                        with contextlib.suppress(Exception):
                            # mirroring the escalation into the service desk is best effort:
                            # the local incident is already recorded and must not be lost
                            await desk.post(
                                f"/v1/desk/tickets/{incident_ref}/escalate",
                                {
                                    "reason": "agent escalation after failed verification",
                                    "assignee": "tier2-oncall",
                                },
                            )
                elif outcome == RunStatus.completed.value and incident_ref:
                    desk = self._desk_client(run, user, session, sandbox)
                    with contextlib.suppress(Exception):
                        # closing the mirrored ticket is best effort, same reasoning above
                        await desk.post(
                            f"/v1/desk/tickets/{incident_ref}/resolve",
                            {"resolution": current.get("resolution") or "resolved autonomously"},
                        )

                resolution_text = current.get("resolution") or ""
                if outcome == RunStatus.awaiting_user.value and not resolution_text:
                    resolution_text = (
                        "Preciso de mais informações para continuar com segurança. "
                        "Pode confirmar o identificador do recurso afetado?"
                    )
                if outcome == RunStatus.escalated.value:
                    ticket_note = f" como {incident_ref}" if incident_ref else ""
                    resolution_text = (f"{resolution_text} " if resolution_text else "") + (
                        "Verificação automática não confirmou a correção. "
                        f"Caso escalado{ticket_note} para o time T2."
                    )
                elif blocked:
                    resolution_text = (
                        "A solicitação foi bloqueada pela política de segurança e "
                        "registrada para auditoria."
                    )
                elif not resolution_text:
                    execution = current.get("execution") or {}
                    resolution_text = execution.get("summary") or "Solicitação atendida."

                message = Message(
                    session_id=run.session_id,
                    tenant_id=run.tenant_id,
                    run_id=run.id,
                    role="assistant",
                    content=resolution_text,
                    meta={
                        "outcome": outcome,
                        "incident_ref": incident_ref,
                        "policy": current.get("policy", {}),
                        "verification": verification,
                    },
                )
                session.add(message)
                chat = await session.get(ChatSession, run.session_id)
                if chat is not None and chat.scenario is None and run.scenario:
                    chat.scenario = run.scenario
                # The *run* ends here; the conversation stays open so the user can ask a
                # follow-up question. Sessions are closed explicitly by the user.
                await session.commit()
                return (
                    {
                        "resolution": resolution_text,
                        "outcome": outcome,
                        "incident_ref": incident_ref,
                        # The run stays "running" until the audit entry is written, so a
                        # terminal status always means the trail is durable.
                        "notes": [*current.get("notes", []), f"outcome={outcome}"],
                    },
                    f"outcome={outcome}" + (f" incident={incident_ref}" if incident_ref else ""),
                    {"outcome": outcome, "incident_ref": incident_ref},
                )

            return await self._step(run, session, state, "resolve_or_escalate", "supervisor", impl)

        async def audit_and_report(state: AgentState):
            async def impl(current: AgentState):
                outcome = current.get("outcome", RunStatus.failed.value)
                usage = (
                    await session.execute(
                        select(
                            func.coalesce(func.sum(LLMUsage.prompt_tokens), 0),
                            func.coalesce(func.sum(LLMUsage.completion_tokens), 0),
                            func.coalesce(func.sum(LLMUsage.cost_usd), 0.0),
                        ).where(LLMUsage.run_id == run.id)
                    )
                ).one()
                payload = {
                    "run_id": run.id,
                    "session_id": run.session_id,
                    "outcome": outcome,
                    "intent": current.get("intent"),
                    "severity": current.get("severity"),
                    "policy": current.get("policy_decision"),
                    "tool": current.get("action_tool"),
                    "incident_ref": current.get("incident_ref"),
                    "tokens": int(usage[0]) + int(usage[1]),
                    "cost_usd": float(usage[2]),
                    "iterations": current.get("iterations", 0),
                }
                await AuditLog(session).append(
                    tenant_id=run.tenant_id,
                    action="run.completed",
                    actor_id=user.id,
                    actor_role=user.role,
                    resource=run.id,
                    decision=outcome,
                    payload=payload,
                )
                duration = time.time() - self._started.get(run.id, time.time())
                AGENT_RUNS.labels(status=outcome, scenario=run.scenario or "unclassified").inc()
                AGENT_LATENCY.labels(scenario=run.scenario or "unclassified").observe(duration)
                await self._emit(
                    run.id, "run.completed", {**payload, "duration_s": round(duration, 3)}
                )
                return (
                    {
                        "status": outcome,
                        "outcome": outcome,
                        "duration_ms": int(duration * 1000),
                        # Persisted so the UI and the evaluation harness report the
                        # same real numbers the audit entry recorded.
                        "tokens": int(usage[0]) + int(usage[1]),
                        "cost_usd": float(usage[2]),
                        "notes": [*current.get("notes", []), "audit written"],
                    },
                    f"run finished as {outcome}",
                    payload,
                )

            return await self._step(run, session, state, "audit_and_report", "supervisor", impl)

        def route_after_approval(current: AgentState) -> str:
            if current.get("status") == RunStatus.awaiting_approval.value:
                return "pause"
            if current.get("blocked") or not current.get("action_tool"):
                return "skip"
            return "execute"

        def route_after_verify(current: AgentState) -> str:
            verification = current.get("verification") or {}
            if verification.get("skipped") or verification.get("passed", False):
                return "resolve"
            if int(current.get("attempts", 0)) > MAX_TOOL_RETRIES:
                return "resolve"
            if current.get("fault_mode") == "validation":
                return "resolve"
            if (current.get("policy") or {}).get("risk") == "high":
                return "resolve"
            return "retry"

        return {
            "authenticate": authenticate,
            "classify_intent": classify_intent,
            "assess_severity": assess_severity,
            "retrieve_knowledge": retrieve_knowledge,
            "investigate": investigate,
            "select_action": select_action,
            "evaluate_policy": evaluate_policy,
            "request_approval": request_approval,
            "execute_tool": execute_tool,
            "verify_outcome": verify_outcome,
            "resolve_or_escalate": resolve_or_escalate,
            "audit_and_report": audit_and_report,
            "route_after_approval": route_after_approval,
            "route_after_verify": route_after_verify,
        }

    # ------------------------------------------------------------------ lifecycle
    async def start_run(self, run_id: str) -> None:
        self._started[run_id] = time.time()
        ACTIVE_RUNS.inc()
        try:
            async with self.db.session() as session:
                run = await session.get(WorkflowRun, run_id)
                if run is None:
                    raise WorkflowAbort(f"run {run_id} not found")
                user = await session.get(User, run.user_id)
                tenant = await session.get(Tenant, run.tenant_id)
                if user is None or tenant is None:
                    raise WorkflowAbort("run owner or tenant missing")
                actor = Actor(
                    id=user.id,
                    role=user.role,
                    email=user.email,
                    locale=user.locale,
                    tenant_id=user.tenant_id,
                    is_active=user.is_active,
                )
                tenant_ref = TenantRef(id=tenant.id, slug=tenant.slug)
                message = (
                    await session.execute(
                        select(Message)
                        .where(Message.session_id == run.session_id, Message.role == "user")
                        .order_by(Message.created_at.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if message is None:
                    raise WorkflowAbort("no user message attached to the run")

                saved = dict(run.state or {})
                state: AgentState = {
                    **saved,
                    "run_id": run.id,
                    "tenant_id": run.tenant_id,
                    "session_id": run.session_id,
                    "user_id": run.user_id,
                    "role": user.role,
                    "email": user.email,
                    "locale": user.locale,
                    "user_message": message.content,
                    "scenario": run.scenario,
                    "fault_mode": saved.get("fault_mode"),
                    "trace_id": run.trace_id or current_trace_id() or uuid.uuid4().hex,
                    "notes": saved.get("notes", []),
                    "errors": saved.get("errors", []),
                    "iterations": int(run.iterations or 0),
                    "attempts": int(saved.get("attempts", 0)),
                    # Início lógico do workflow: base do limite de duração. Vem do
                    # estado salvo para que a recuperação não reinicie o relógio.
                    "started_epoch": float(saved.get("started_epoch") or time.time()),
                    "llm_calls": int(saved.get("llm_calls", 0)),
                    "tokens": int(saved.get("tokens", 0)),
                    "status": RunStatus.running.value,
                }
                self._counters[run.id] = {
                    "calls": int(saved.get("llm_calls", 0)),
                    "tokens": int(saved.get("tokens", 0)),
                    "started": float(state["started_epoch"]),
                }
                run.status = RunStatus.running.value
                await session.commit()

                sandbox = self._sandbox(run, actor)
                nodes = self._nodes(run, session, actor, tenant_ref, sandbox)
                graph = build_graph(nodes)
                try:
                    async with asyncio.timeout(self.settings.workflow_timeout_seconds):
                        await graph.ainvoke(state, config={"recursion_limit": 60})
                except TimeoutError:
                    await self._fail_run(session, run, actor, "workflow timeout exceeded")
                except WorkflowAbort as exc:
                    await self._fail_run(session, run, actor, str(exc))
                finally:
                    await sandbox.aclose()
        finally:
            ACTIVE_RUNS.dec()
            self._started.pop(run_id, None)
            await self._refresh_session_gauge()

    # -------------------------------------------------------------- governança
    def bind_redis(self, client: Any | None) -> None:
        """Troca os primitivos em memória pelas versões distribuídas.

        Sem Redis (testes, execução local sem infra) tudo continua funcionando
        com estado por processo — só não há coordenação entre réplicas.
        """
        self.redis = client
        if client is None:
            return
        self.budget = RedisBudgetLedger(client)
        self.gate = RedisConcurrencyGate(client)
        self.dlq = DeadLetterQueue(client, max_attempts=self.settings.run_max_attempts)
        self.leases = LeaseManager(client, ttl_seconds=self.settings.lease_ttl_seconds)
        self.queue_guard = QueueGuard(client, limit=self.settings.max_queue_depth)
        self.tokens = TokenWindow(client)

    def set_lease(self, run_id: str, lease: Any) -> None:
        self._leases[run_id] = lease

    def clear_lease(self, run_id: str, lease: Any) -> None:
        if self._leases.get(run_id) is lease:
            self._leases.pop(run_id, None)

    async def assert_lease(self, run_id: str) -> None:
        """Fencing: barra a mutação se outro worker já assumiu o run.

        Um worker que perdeu a posse pode continuar executando por alguns
        milissegundos; sem esta checagem ele mutaria o ambiente do cliente depois
        de perder o direito de fazê-lo.
        """
        lease = self._leases.get(run_id)
        if lease is None:
            return
        if not await self.leases.is_current(lease):
            await self._emit(
                run_id,
                "lease.lost",
                {"fence": lease.fence, "owner": lease.owner},
            )
            raise LimitExceeded("lease", "lease lost to another worker")

    async def _effective_limits(self, tenant_id: str, user_id: str) -> BudgetLimits:
        """Limites efetivos do usuário: override administrativo vence o default."""
        override: dict[str, Any] = {}
        if self.governance is not None:
            override = await self.governance.get(tenant_id, user_id)
        return BudgetLimits(
            user_day_usd=override.get("user_day_usd") or self.settings.budget_user_usd_day,
            user_month_usd=override.get("user_month_usd") or self.settings.budget_user_usd_month,
            tenant_day_usd=self.settings.budget_tenant_usd_day,
            tenant_month_usd=self.settings.budget_tenant_usd_month,
        )

    async def _disabled_models(self, tenant_id: str) -> set[str]:
        if self.governance is None:
            return set()
        try:
            return await self.governance.disabled_models(tenant_id)
        except Exception as exc:  # noqa: BLE001
            # Fail-closed: se não dá para saber quais modelos estão proibidos,
            # liberar tudo é a escolha errada. Falhar é auditável; liberar não.
            if self.settings.governance_fail_closed:
                LIMIT_BLOCKS.labels(scope="governance_unavailable").inc()
                raise LimitExceeded(
                    "governance_unavailable",
                    f"governança indisponível: {type(exc).__name__}",
                ) from exc
            return set()

    def _estimate_tokens(self, context: Any) -> int:
        """Estimativa da chamada inteira: entrada por caracteres + teto de saída.

        4 caracteres por token é a regra prática para inglês/português; a saída usa
        o teto configurado porque é isso que o provedor pode cobrar.
        """
        prompt_chars = len(build_prompt_text(context))
        return math.ceil(prompt_chars / 4) + self.settings.llm_max_output_tokens

    async def _check_governance(self, tenant_id: str, user_id: str) -> bool:
        """Bloqueio de usuário e kill switch do tenant.

        Devolve True quando a inferência real deve ser suspensa (degradando para o
        provider simulado e dizendo isso explicitamente), e levanta quando o
        usuário está bloqueado — bloqueio não é degradação, é negação.
        """
        if self.governance is None:
            return False
        try:
            override = await self.governance.get(tenant_id, user_id)
            blocked = bool(override.get("blocked"))
            inference_off = not await self.governance.inference_enabled(tenant_id)
        except Exception as exc:  # noqa: BLE001
            # Fail-closed: sem saber os limites, liberar é a escolha errada.
            if self.settings.governance_fail_closed:
                LIMIT_BLOCKS.labels(scope="governance_unavailable").inc()
                raise LimitExceeded(
                    "governance_unavailable",
                    f"governança indisponível ao ler limites: {type(exc).__name__}",
                ) from exc
            return False
        if blocked:
            LIMIT_BLOCKS.labels(scope="user_blocked").inc()
            raise LimitExceeded("user_blocked", "user blocked by an administrator")
        if inference_off:
            LIMIT_BLOCKS.labels(scope="inference_disabled").inc()
            return True
        return False

    async def _enforce_workflow_limits(self, state: AgentState) -> None:
        """Tetos por workflow: chamadas, tokens e duração.

        Os valores vêm do override administrativo do usuário quando existir; caso
        contrário, do ambiente. Sem isso, configurar "máx. 3 chamadas" na
        interface não teria efeito nenhum.
        """
        counters = self._counters.get(str(state.get("run_id")), {})
        override: dict[str, Any] = {}
        if self.governance is not None:
            with contextlib.suppress(Exception):
                override = await self.governance.get(
                    str(state.get("tenant_id")), str(state.get("user_id"))
                )
        max_calls = int(override.get("max_calls") or self.settings.workflow_max_llm_calls or 0)
        max_tokens = int(override.get("max_tokens") or self.settings.workflow_max_tokens or 0)

        calls = int(counters.get("calls", 0))
        if max_calls and calls >= max_calls:
            LIMIT_BLOCKS.labels(scope="workflow_calls").inc()
            raise LimitExceeded(
                "workflow_calls", f"workflow reached {calls} LLM calls (max {max_calls})"
            )
        tokens = int(counters.get("tokens", 0))
        if max_tokens and tokens >= max_tokens:
            LIMIT_BLOCKS.labels(scope="workflow_tokens").inc()
            raise LimitExceeded(
                "workflow_tokens",
                f"workflow consumed {tokens} tokens (max {max_tokens})",
            )
        started = float(counters.get("started") or 0.0)
        if started and self.settings.workflow_max_seconds:
            elapsed = time.time() - started
            if elapsed > self.settings.workflow_max_seconds:
                LIMIT_BLOCKS.labels(scope="workflow_duration").inc()
                limit = self.settings.workflow_max_seconds
                raise LimitExceeded(
                    "workflow_duration", f"workflow running for {elapsed:.0f}s (max {limit}s)"
                )

    async def _check_budget_alerts(self, run_id: str, tenant_id: str, user_id: str) -> None:
        """Alertas em 50/80/90/100% do orçamento do usuário."""
        if not self.settings.budget_user_usd_month:
            return
        usage = await self.budget.usage(tenant_id=tenant_id, user_id=user_id)
        ratio = (usage.spent_usd + usage.reserved_usd) / self.settings.budget_user_usd_month
        for threshold in self.settings.budget_alert_thresholds:
            if ratio >= threshold / 100:
                BUDGET_ALERT.labels(threshold=str(threshold)).set(ratio)
        await self._emit(
            run_id,
            "budget.usage",
            {
                "ratio": round(ratio, 4),
                "spent_usd": usage.spent_usd,
                "reserved_usd": usage.reserved_usd,
                "unknown_usd": usage.unknown_usd,
            },
        )

    async def refresh_gauges(self) -> None:
        """Recalcula gauges globais (uso: fim de batch do worker e scrape)."""
        await self._refresh_session_gauge()
        with contextlib.suppress(Exception):  # métrica nunca derruba um run
            BUDGET_RESERVATIONS.set(await self.budget.pending())

    async def _refresh_session_gauge(self) -> None:
        """Sessions with a run currently in flight (cheap, bounded query)."""
        try:
            async with self.db.session() as session:
                count = (
                    await session.execute(
                        select(func.count(func.distinct(WorkflowRun.session_id))).where(
                            WorkflowRun.status.in_(["queued", "running", "awaiting_approval"])
                        )
                    )
                ).scalar_one()
            CONCURRENT_SESSIONS.set(int(count))
        except Exception:  # noqa: BLE001 - metrics must never break a run
            return

    async def _fail_run(self, session: Any, run: WorkflowRun, user: Actor, reason: str) -> None:
        attempts = int((run.state or {}).get("recoveries", 0)) + 1
        run.state = {**(run.state or {}), "recoveries": attempts}
        if await self.dlq.push(
            run_id=run.id, tenant_id=run.tenant_id, reason=reason, attempts=attempts
        ):
            reason = f"{reason} (dead-lettered after {attempts} attempts)"
        # Read the identifiers once: a partially failed workflow may have left the
        # session with expired instances, and a sync attribute read would raise.
        run_id = run.id
        tenant_id = run.tenant_id
        scenario = run.scenario or "unclassified"
        run.status = RunStatus.failed.value
        run.error = truncate(reason, 500)
        run.finished_at = datetime.now(UTC)
        await session.commit()
        await AuditLog(session).append(
            tenant_id=tenant_id,
            action="run.failed",
            actor_id=user.id,
            actor_role=user.role,
            resource=run_id,
            decision="fail",
            payload={"reason": reason},
        )
        AGENT_RUNS.labels(status=RunStatus.failed.value, scenario=scenario).inc()
        await self._emit(run_id, "run.failed", {"run_id": run_id, "reason": reason})

    async def resume_run(
        self, *, run_id: str, approved: bool, note: str | None, decided_by: Principal
    ) -> None:
        self._started[run_id] = time.time()
        ACTIVE_RUNS.inc()
        try:
            async with self.db.session() as session:
                run = await session.get(WorkflowRun, run_id)
                if run is None:
                    raise WorkflowAbort(f"run {run_id} not found")
                if run.status != RunStatus.awaiting_approval.value:
                    raise WorkflowAbort(f"run {run_id} is not awaiting approval")
                user = await session.get(User, run.user_id)
                tenant = await session.get(Tenant, run.tenant_id)
                if user is None or tenant is None:
                    raise WorkflowAbort("run owner or tenant missing")
                actor = Actor(
                    id=user.id,
                    role=user.role,
                    email=user.email,
                    locale=user.locale,
                    tenant_id=user.tenant_id,
                    is_active=user.is_active,
                )
                tenant_ref = TenantRef(id=tenant.id, slug=tenant.slug)
                # The route persists the decision atomically before waking us, so we
                # accept any decided approval for this run (latest wins).
                approval = (
                    await session.execute(
                        select(Approval)
                        .where(
                            Approval.run_id == run.id,
                            Approval.status.in_(["pending", "approved", "rejected", "expired"]),
                        )
                        .order_by(Approval.created_at.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if approval is None:
                    raise WorkflowAbort("no approval for this run")
                if ensure_utc(approval.expires_at) <= datetime.now(UTC):
                    if approval.status != "expired":
                        approval.status = "expired"
                        PENDING_APPROVALS.dec()
                    run.status = RunStatus.escalated.value
                    await session.commit()
                    raise WorkflowAbort("approval expired")
                if approval.requested_by == decided_by.user_id:
                    raise WorkflowAbort("requester cannot approve their own action")

                expected_status = "approved" if approved else "rejected"
                if approval.status not in {expected_status, "pending"}:
                    raise WorkflowAbort(f"approval already {approval.status}")
                if approval.status == "pending":
                    approval.status = expected_status
                    approval.decided_by = decided_by.user_id
                    approval.decided_at = datetime.now(UTC)
                    approval.decision_note = note
                    PENDING_APPROVALS.dec()
                state: AgentState = {
                    **dict(run.state or {}),
                    "approval_status": approval.status,
                    "status": RunStatus.running.value,
                }
                if not approved:
                    state["blocked"] = True
                    state["policy_decision"] = "deny"
                # Retomada após aprovação: os contadores continuam de onde pararam,
                # senão o teto por workflow voltaria a zero no meio do trabalho.
                persisted = dict(run.state or {})
                self._counters[run.id] = {
                    "calls": int(persisted.get("llm_calls", 0)),
                    "tokens": int(persisted.get("tokens", 0)),
                    "started": float(persisted.get("started_epoch") or time.time()),
                }
                run.status = RunStatus.running.value
                await session.commit()
                await AuditLog(session).append(
                    tenant_id=run.tenant_id,
                    action="approval.decided",
                    actor_id=decided_by.user_id,
                    actor_role=decided_by.role,
                    resource=approval.tool,
                    decision=approval.status,
                    payload={"approval_id": approval.id, "run_id": run.id, "note": note},
                )
                await self._emit(
                    run.id,
                    "approval.decided",
                    {
                        "approval_id": approval.id,
                        "status": approval.status,
                        "decided_by": decided_by.email,
                        "note": note,
                    },
                )

                sandbox = self._sandbox(run, actor)
                nodes = self._nodes(run, session, actor, tenant_ref, sandbox)
                chain = (
                    ["execute_tool", "verify_outcome", "resolve_or_escalate", "audit_and_report"]
                    if approved
                    else ["resolve_or_escalate", "audit_and_report"]
                )
                try:
                    async with asyncio.timeout(self.settings.workflow_timeout_seconds):
                        for name in chain:
                            partial = await nodes[name](state)
                            state = {**state, **partial}
                except TimeoutError:
                    await self._fail_run(session, run, actor, "workflow timeout on resume")
                except WorkflowAbort as exc:
                    await self._fail_run(session, run, actor, str(exc))
                finally:
                    await sandbox.aclose()
        finally:
            ACTIVE_RUNS.dec()
            self._started.pop(run_id, None)
