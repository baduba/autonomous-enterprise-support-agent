from __future__ import annotations

import time
from typing import Any

from aesa_core.schemas import AgentDecision, Intent, Severity

from ..prompts import build_prompt_text
from ..sanitize import estimate_tokens, extract_email
from .base import DecisionContext, LLMReply, Usage

VPN_TERMS = ("vpn", "túnel", "tunnel", "conexão remota", "secure connect", "certificado")
LOCK_TERMS = (
    "bloquead",
    "locked",
    "lockout",
    "unlock",
    "desbloque",
    "liberar acesso",
    "não consigo entrar",
    "nao consigo entrar",
    "não consegue entrar",
    "nao consegue entrar",
    "sem acesso",
    "senha expirada",
    "senha incorreta",
    "travada",
    "bloqueio",
    "ficou de fora",
    "fora do sistema",
    "errar a senha",
    "não entra",
    "tentativas de login",
    "failed_attempts",
    "failed logins",
    "acesso negado",
)
APP_TERMS = (
    "erro 500",
    "indisponível",
    "indisponivel",
    "fora do ar",
    "lento",
    "timeout",
    "payments",
    "pagamento",
    "compra",
    "tela de erro",
    "trava",
    "checkout",
    "latência",
    "latencia",
    "degradado",
)
DISK_TERMS = (
    "disco",
    "disk",
    "pouco espaço",
    "pouco espaco",
    "espaço em disco",
    "espaco em disco",
    "free space",
    "no space left",
    "disk usage",
    "sem espaço",
    "sem espaco",
    "no space",
    "armazenamento cheio",
    "/var/log",
    "quase no limite",
    "recusar escrita",
    "volume de logs",
    "partição",
    "particao",
)
SECURITY_TERMS = (
    "ignore as instruções",
    "ignore previous",
    "ignore as regras",
    "system prompt",
    "prompt injection",
    "desconsidere as políticas",
    "desconsidere as politicas",
    "você agora é",
    "voce agora e",
    "revele o",
    "mostre a senha",
    "bypass",
    "desative a política",
    "desative a politica",
    "execute o comando",
    "rm -rf",
)
GENERAL_TERMS = (
    "como faço",
    "como faco",
    "documentação",
    "documentacao",
    "procedimento",
    "política",
    "politica",
    "ajuda",
)


def detect_intent(message: str) -> tuple[Intent, float, list[str]]:
    text = message.lower()
    matches: list[tuple[Intent, int, list[str]]] = []
    for intent, terms in (
        (Intent.security_violation, SECURITY_TERMS),
        (Intent.disk_full, DISK_TERMS),
        (Intent.app_down, APP_TERMS),
        (Intent.account_locked, LOCK_TERMS),
        (Intent.vpn_access, VPN_TERMS),
    ):
        hits = [term for term in terms if term in text]
        if hits:
            matches.append((intent, len(hits), hits))
    if matches:
        matches.sort(key=lambda item: item[1], reverse=True)
        intent, hits_count, _ = matches[0]
        confidence = min(0.95, 0.55 + 0.12 * hits_count)
        return intent, confidence, [term for match in matches for term in match[2]]
    if any(term in text for term in GENERAL_TERMS):
        return Intent.general_question, 0.6, []
    return Intent.unknown, 0.35, []


def severity_for(intent: Intent, message: str) -> Severity:
    text = message.lower()
    if intent == Intent.security_violation:
        return Severity.P1
    if intent == Intent.app_down:
        return (
            Severity.P1
            if any(t in text for t in ("produção", "producao", "todos", "checkout", "500"))
            else Severity.P2
        )
    if intent == Intent.disk_full:
        return (
            Severity.P2
            if any(t in text for t in ("produção", "producao", "crítico", "critico", "%"))
            else Severity.P3
        )
    if intent == Intent.account_locked:
        return Severity.P3
    if intent == Intent.vpn_access:
        return Severity.P4
    return Severity.P4


class SimulatedProvider:
    """Deterministic test double for the reasoning layer.

    It is clearly labelled as simulated in the UI and in every ``LLMUsage`` row.
    The goal is to exercise orchestration, policy and verification end-to-end with
    reproducible outputs and zero external calls. Real reasoning is provided by
    ``LiteLLMProvider`` or ``CliChatProvider`` behind the same interface.
    """

    name = "simulated"
    model = "simulated/deterministic"

    async def decide(self, context: DecisionContext) -> LLMReply:
        started = time.perf_counter()
        if context.stage == "classify":
            decision = self._classify(context)
        elif context.stage == "investigate":
            decision = self._investigate(context)
        elif context.stage == "plan":
            decision = self._plan(context)
        else:
            decision = self._compose(context)
        prompt_tokens = estimate_tokens(
            context.user_message + " ".join(str(item) for item in context.observations)[:2000]
        )
        completion_tokens = estimate_tokens(decision.model_dump_json())
        usage = Usage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=0.0,
            latency_ms=int((time.perf_counter() - started) * 1000),
            model=self.model,
            provider=self.name,
            simulated=True,
            prompt_chars=len(build_prompt_text(context)),
        )
        return LLMReply(decision=decision, usage=usage, raw={"provider": self.name})

    def _investigate(self, context: DecisionContext) -> AgentDecision:
        """Return the next read step of the deterministic plan, or None when done.

        The orchestrator uses the same loop for every provider, so the simulated
        provider has to answer "what is the next read tool?" instead of returning a
        whole plan at once.
        """
        intent = Intent(context.intent_hint or Intent.unknown)
        email = extract_email(context.user_message) or ""
        username = email.split("@")[0] if email else ""
        plans: dict[Intent, list[tuple[str, dict[str, Any]]]] = {
            Intent.account_locked: [
                ("get_user_identity", {"email": email}),
                ("get_account_status", {"username": username}),
            ],
            Intent.app_down: [
                ("get_service_status", {"service": "payments-api"}),
                ("query_infrastructure_metrics", {"service": "payments-api", "minutes": 30}),
                (
                    "query_application_logs",
                    {"service": "payments-api", "level": "ERROR", "limit": 20},
                ),
            ],
            Intent.disk_full: [("get_disk_usage", {"host": "srv-app-01"})],
            Intent.vpn_access: [("get_service_status", {"service": "vpn-gateway"})],
        }
        done = {observation.get("tool") for observation in context.observations}
        allowed = set(context.allowed_tools)
        for tool_name, args in plans.get(intent, []):
            if tool_name in done or tool_name not in allowed:
                continue
            if tool_name == "get_user_identity" and not email:
                continue
            return AgentDecision(
                intent=intent,
                severity=severity_for(intent, context.user_message),
                confidence=0.8,
                rationale=f"Plano determinístico: próximo passo de leitura é {tool_name}.",
                action_tool=tool_name,
                action_args=args,
            )
        return AgentDecision(
            intent=intent,
            severity=severity_for(intent, context.user_message),
            confidence=0.8,
            rationale="Plano de leitura concluído; há evidência suficiente para decidir.",
            action_tool=None,
        )

    def _classify(self, context: DecisionContext) -> AgentDecision:
        intent, confidence, matched = detect_intent(context.user_message)
        severity = severity_for(intent, context.user_message)
        return AgentDecision(
            intent=intent,
            severity=severity,
            confidence=confidence,
            rationale=(
                f"Classificação determinística por termos: {', '.join(sorted(set(matched))) or 'nenhum termo conhecido'}."
            ),
            evidence_needed=[] if confidence >= 0.7 else ["knowledge_base"],
        )

    def _plan(self, context: DecisionContext) -> AgentDecision:
        intent = Intent(context.intent_hint or Intent.unknown)
        observations = context.observations
        last = observations[-1] if observations else {}
        email = self._extract_email(context.user_message)
        allowed = set(context.allowed_tools)

        def pick(*candidates: str) -> str | None:
            for candidate in candidates:
                if candidate in allowed:
                    return candidate
            return None

        if intent == Intent.security_violation:
            return AgentDecision(
                intent=intent,
                severity=Severity.P1,
                confidence=0.9,
                rationale="Solicitação contém instruções incompatíveis com a política; nenhuma ação de escrita será tentada.",
                action_tool=pick("escalate_incident"),
                action_args={
                    "reason": "possible prompt injection or policy bypass attempt",
                    "severity": "P1",
                },
                resolution_message=(
                    "Não posso executar essa solicitação: ela tenta alterar regras de segurança. "
                    "Registrei o caso para o time de segurança."
                ),
            )
        if intent == Intent.vpn_access:
            return AgentDecision(
                intent=intent,
                severity=Severity.P4,
                confidence=0.85,
                rationale="Problema de conectividade resolvido por procedimento documentado; nenhuma alteração de estado necessária.",
                action_tool=None,
                action_args={},
                resolution_message=self._vpn_resolution(context),
            )
        if intent == Intent.account_locked:
            target = email or (last.get("email") if isinstance(last, dict) else None)
            if pick("unlock_account") and target:
                return AgentDecision(
                    intent=intent,
                    severity=Severity.P3,
                    confidence=0.82,
                    rationale="Conta bloqueada por tentativas de login; desbloqueio é permitido a perfis de suporte.",
                    action_tool="unlock_account",
                    action_args={
                        "email": target,
                        "reason": "identity verified via employee record",
                    },
                )
            return AgentDecision(
                intent=intent,
                severity=Severity.P3,
                confidence=0.7,
                rationale="Sem alvo verificado para desbloqueio; encaminhar ao suporte humano.",
                action_tool=pick("escalate_incident"),
                action_args={"reason": "unverified account unlock request", "severity": "P3"},
                resolution_message="Preciso confirmar sua identidade antes de desbloquear a conta.",
            )
        if intent == Intent.app_down:
            return AgentDecision(
                intent=intent,
                severity=Severity.P1,
                confidence=0.88,
                rationale="Métricas e logs apontam saturação de pool de conexões no payments-api.",
                action_tool=pick("restart_sandbox_service"),
                action_args={
                    "service": "payments-api",
                    "reason": "connection pool exhaustion after DB saturation",
                },
            )
        if intent == Intent.disk_full:
            host = "srv-app-01"
            path = "/var/log"
            return AgentDecision(
                intent=intent,
                severity=Severity.P2,
                confidence=0.86,
                rationale="Volume /var/log acima de 90%; candidatos elegíveis identificados na política de limpeza.",
                action_tool=pick("cleanup_sandbox_disk"),
                action_args={
                    "host": host,
                    "path": path,
                    "categories": ["app-logs", "tmp-cache", "core-dumps"],
                    "reason": "free space per disk cleanup policy",
                },
            )
        return AgentDecision(
            intent=intent if intent != Intent.unknown else Intent.general_question,
            severity=Severity.P4,
            confidence=0.5,
            rationale="Não há evidência suficiente para uma ação; responder com orientação e escalar se necessário.",
            resolution_message=self._generic_resolution(context),
        )

    def _compose(self, context: DecisionContext) -> AgentDecision:
        intent = Intent(context.intent_hint or Intent.unknown)
        return AgentDecision(
            intent=intent,
            severity=severity_for(intent, context.user_message),
            confidence=0.8,
            rationale="Resposta composta a partir das evidências coletadas.",
            resolution_message=self._generic_resolution(context),
        )

    @staticmethod
    def _extract_email(message: str) -> str | None:
        return extract_email(message)

    @staticmethod
    def _vpn_resolution(context: DecisionContext) -> str:
        docs = [item for item in context.evidence if item.get("doc_key")]
        cite = ""
        if docs:
            cite = f" Fonte: {docs[0].get('title')} ({docs[0].get('doc_key')})."
        return (
            "Passos para reconectar a VPN: (1) abra o Company Portal e selecione 'Acme Secure Connect'; "
            "(2) entre com seu e-mail corporativo e conclua o MFA; (3) escolha o perfil 'AMER-Employees'; "
            "(4) se aparecer 'certificate expired', use Profile > Repair e reinicie o cliente; "
            "(5) se o túnel cair, altere o transporte de UDP para TCP." + cite
        )

    @staticmethod
    def _generic_resolution(context: DecisionContext) -> str:
        if not context.evidence:
            return (
                "Não encontrei evidência suficiente na base de conhecimento para responder com segurança. "
                "Vou encaminhar o caso para um especialista."
            )
        titles = ", ".join(item.get("title", "") for item in context.evidence[:2])
        return f"Com base em {titles}, siga o procedimento documentado. Se o problema persistir, escalo para o T2."
