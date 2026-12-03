"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

export type Locale = "pt-BR" | "en-US";

const STORAGE_KEY = "aesa.locale";

const dictionary = {
  "pt-BR": {
    "app.name": "AESA",
    "app.tagline": "Autonomous Enterprise Support Agent",
    "nav.ops": "Operations Center",
    "nav.agent": "Live Agent",
    "nav.incidents": "Incidentes",
    "nav.governance": "Governança",
    "nav.observability": "Observabilidade & FinOps",
    "nav.tools": "Ferramentas & Políticas",
    "action.logout": "Sair",
    "action.reset": "Resetar demo",
    "action.refresh": "Atualizar",
    "action.send": "Enviar",
    "action.approve": "Aprovar",
    "action.reject": "Rejeitar",
    "action.newSession": "Nova sessão",
    "action.useScenario": "Usar cenário",
    "login.title": "Entrar no AESA",
    "login.subtitle": "Plataforma de suporte corporativo autônomo — dados sintéticos",
    "login.email": "E-mail corporativo",
    "login.password": "Senha",
    "login.submit": "Entrar",
    "login.demoAccounts": "Contas de demonstração",
    "login.demoHint": "Clique em uma conta para preencher o formulário. Senha demo:",
    "login.error": "Não foi possível autenticar.",
    "theme.toggle": "Alternar tema",
    "label.language": "Idioma",
    "common.loading": "Carregando…",
    "common.empty": "Nenhum registro.",
    "common.real": "Real",
    "common.synthetic": "Sintético",
    "common.projection": "Projeção",
    "common.simulatedLlm": "LLM simulado",
    "common.realLlm": "LLM real",
    "common.role": "Perfil",
    "common.tenant": "Tenant",
    "common.status": "Status",
    "common.severity": "Severidade",
    "common.risk": "Risco",
    "common.tool": "Ferramenta",
    "common.latency": "Latência",
    "common.cost": "Custo",
    "common.tokens": "Tokens",
    "common.trace": "Trace ID",
    "ops.title": "Operations Center",
    "ops.subtitle": "Chamados, SLA, resolução autônoma, erros, custos e impacto financeiro.",
    "ops.sessions": "Sessões",
    "ops.activeSessions": "Sessões ativas",
    "ops.autonomousRate": "Resolução autônoma",
    "ops.escalationRate": "Escalonamento",
    "ops.toolSuccess": "Sucesso de ferramentas",
    "ops.policyBlocks": "Bloqueios de política",
    "ops.pendingApprovals": "Aprovações pendentes",
    "ops.openIncidents": "Incidentes abertos",
    "ops.p95": "Latência P95",
    "ops.ttft": "Time to first step",
    "ops.cost": "Custo de inferência",
    "ops.recentSessions": "Sessões recentes",
    "ops.byScenario": "Execuções por cenário",
    "ops.bySeverity": "Execuções por severidade",
    "ops.runVolume": "Execuções por hora",
    "ops.window": "Janela",
    "agent.title": "Live Agent",
    "agent.subtitle": "Chat com streaming e timeline de execução auditável.",
    "agent.placeholder": "Descreva seu problema…",
    "agent.timeline": "Timeline de execução",
    "agent.workflowState": "Estado do workflow",
    "agent.currentNode": "Nó atual",
    "agent.agent": "Agente",
    "agent.evidence": "Evidências",
    "agent.policy": "Decisão de política",
    "agent.approval": "Aprovação",
    "agent.verification": "Verificação",
    "agent.fault": "Simular falha",
    "agent.faultNone": "Nenhuma",
    "agent.scenarios": "Cenários reproduzíveis",
    "agent.live": "Ao vivo",
    "agent.reconnecting": "Reconectando…",
    "agent.sseConnected": "Stream conectado",
    "agent.noRun": "Envie uma mensagem para iniciar uma execução.",
    "incidents.title": "Gestão de Incidentes",
    "incidents.subtitle": "Chamados, severidade, SLA, responsável, diagnóstico e evidências.",
    "incidents.ref": "Ref",
    "incidents.subject": "Assunto",
    "incidents.assignee": "Responsável",
    "incidents.sla": "SLA",
    "incidents.overdue": "SLA vencido",
    "incidents.evidence": "Evidências",
    "governance.title": "Governance Center",
    "governance.subtitle": "Aprovações humanas, políticas, permissões e auditoria à prova de adulteração.",
    "governance.pending": "Pendentes",
    "governance.history": "Histórico",
    "governance.policies": "Políticas determinísticas",
    "governance.audit": "Trilha de auditoria",
    "governance.verifyChain": "Verificar integridade",
    "governance.chainValid": "Cadeia íntegra",
    "governance.chainBroken": "Cadeia adulterada",
    "governance.requestedBy": "Solicitado por",
    "governance.expiresAt": "Expira em",
    "governance.note": "Justificativa (opcional)",
    "observability.title": "Observabilidade & FinOps",
    "observability.subtitle": "Telemetria real da aplicação, custos de LLM e impacto financeiro estimado.",
    "observability.source": "Fonte dos dados",
    "observability.runtime": "Runtime",
    "observability.models": "Uso por modelo",
    "observability.budget": "Orçamento mensal",
    "observability.assumptions": "Premissas",
    "observability.projection": "Impacto financeiro estimado",
    "observability.disclaimer": "Valores estimados são projeções sob premissas explícitas, não resultados financeiros auditados.",
    "observability.circuits": "Circuit breakers",
    "observability.queue": "Fila",
    "observability.mode": "Modo LLM",
    "tools.title": "Ferramentas & Políticas",
    "tools.subtitle": "Catálogo de ferramentas com risco, aprovação e escopo por perfil.",
    "tools.approvalRequired": "Requer aprovação",
    "tools.allowedRoles": "Perfis autorizados",
    "tools.youCanUse": "Disponível para você",
    "tools.notAllowed": "Bloqueada para você",
    "tools.rules": "Regras de política",
  },
  "en-US": {
    "app.name": "AESA",
    "app.tagline": "Autonomous Enterprise Support Agent",
    "nav.ops": "Operations Center",
    "nav.agent": "Live Agent",
    "nav.incidents": "Incidents",
    "nav.governance": "Governance",
    "nav.observability": "Observability & FinOps",
    "nav.tools": "Tools & Policies",
    "action.logout": "Sign out",
    "action.reset": "Reset demo",
    "action.refresh": "Refresh",
    "action.send": "Send",
    "action.approve": "Approve",
    "action.reject": "Reject",
    "action.newSession": "New session",
    "action.useScenario": "Use scenario",
    "login.title": "Sign in to AESA",
    "login.subtitle": "Autonomous enterprise support platform — synthetic data",
    "login.email": "Corporate e-mail",
    "login.password": "Password",
    "login.submit": "Sign in",
    "login.demoAccounts": "Demo accounts",
    "login.demoHint": "Pick an account to fill the form. Demo password:",
    "login.error": "Authentication failed.",
    "theme.toggle": "Toggle theme",
    "label.language": "Language",
    "common.loading": "Loading…",
    "common.empty": "No records.",
    "common.real": "Real",
    "common.synthetic": "Synthetic",
    "common.projection": "Projection",
    "common.simulatedLlm": "Simulated LLM",
    "common.realLlm": "Real LLM",
    "common.role": "Role",
    "common.tenant": "Tenant",
    "common.status": "Status",
    "common.severity": "Severity",
    "common.risk": "Risk",
    "common.tool": "Tool",
    "common.latency": "Latency",
    "common.cost": "Cost",
    "common.tokens": "Tokens",
    "common.trace": "Trace ID",
    "ops.title": "Operations Center",
    "ops.subtitle": "Tickets, SLA, autonomous resolution, errors, costs and financial impact.",
    "ops.sessions": "Sessions",
    "ops.activeSessions": "Active sessions",
    "ops.autonomousRate": "Autonomous resolution",
    "ops.escalationRate": "Escalation rate",
    "ops.toolSuccess": "Tool success",
    "ops.policyBlocks": "Policy blocks",
    "ops.pendingApprovals": "Pending approvals",
    "ops.openIncidents": "Open incidents",
    "ops.p95": "P95 latency",
    "ops.ttft": "Time to first step",
    "ops.cost": "Inference cost",
    "ops.recentSessions": "Recent sessions",
    "ops.byScenario": "Runs by scenario",
    "ops.bySeverity": "Runs by severity",
    "ops.runVolume": "Runs per hour",
    "ops.window": "Window",
    "agent.title": "Live Agent",
    "agent.subtitle": "Streaming chat with an auditable execution timeline.",
    "agent.placeholder": "Describe your problem…",
    "agent.timeline": "Execution timeline",
    "agent.workflowState": "Workflow state",
    "agent.currentNode": "Current node",
    "agent.agent": "Agent",
    "agent.evidence": "Evidence",
    "agent.policy": "Policy decision",
    "agent.approval": "Approval",
    "agent.verification": "Verification",
    "agent.fault": "Simulate failure",
    "agent.faultNone": "None",
    "agent.scenarios": "Reproducible scenarios",
    "agent.live": "Live",
    "agent.reconnecting": "Reconnecting…",
    "agent.sseConnected": "Stream connected",
    "agent.noRun": "Send a message to start a run.",
    "incidents.title": "Incident Management",
    "incidents.subtitle": "Tickets, severity, SLA, owner, diagnosis and evidence.",
    "incidents.ref": "Ref",
    "incidents.subject": "Subject",
    "incidents.assignee": "Owner",
    "incidents.sla": "SLA",
    "incidents.overdue": "SLA breached",
    "incidents.evidence": "Evidence",
    "governance.title": "Governance Center",
    "governance.subtitle": "Human approvals, policies, permissions and tamper-evident audit.",
    "governance.pending": "Pending",
    "governance.history": "History",
    "governance.policies": "Deterministic policies",
    "governance.audit": "Audit trail",
    "governance.verifyChain": "Verify integrity",
    "governance.chainValid": "Chain intact",
    "governance.chainBroken": "Chain tampered",
    "governance.requestedBy": "Requested by",
    "governance.expiresAt": "Expires at",
    "governance.note": "Justification (optional)",
    "observability.title": "Observability & FinOps",
    "observability.subtitle": "Real application telemetry, LLM costs and estimated financial impact.",
    "observability.source": "Data source",
    "observability.runtime": "Runtime",
    "observability.models": "Usage by model",
    "observability.budget": "Monthly budget",
    "observability.assumptions": "Assumptions",
    "observability.projection": "Estimated financial impact",
    "observability.disclaimer": "Estimated values are projections under explicit assumptions, not audited financial results.",
    "observability.circuits": "Circuit breakers",
    "observability.queue": "Queue",
    "observability.mode": "LLM mode",
    "tools.title": "Tools & Policies",
    "tools.subtitle": "Tool catalog with risk, approval requirement and role scope.",
    "tools.approvalRequired": "Approval required",
    "tools.allowedRoles": "Allowed roles",
    "tools.youCanUse": "Available to you",
    "tools.notAllowed": "Blocked for you",
    "tools.rules": "Policy rules",
  },
} as const;

type Key = keyof (typeof dictionary)["pt-BR"];

interface I18nValue {
  locale: Locale;
  setLocale: (locale: Locale) => void;
  t: (key: Key, vars?: Record<string, string | number>) => string;
}

const I18nContext = createContext<I18nValue | null>(null);

export function I18nProvider({ children }: { children: React.ReactNode }) {
  const [locale, setLocaleState] = useState<Locale>("pt-BR");

  useEffect(() => {
    const stored = window.localStorage.getItem(STORAGE_KEY) as Locale | null;
    if (stored === "pt-BR" || stored === "en-US") setLocaleState(stored);
  }, []);

  const setLocale = useCallback((next: Locale) => {
    setLocaleState(next);
    window.localStorage.setItem(STORAGE_KEY, next);
    document.documentElement.lang = next;
  }, []);

  const t = useCallback(
    (key: Key, vars?: Record<string, string | number>) => {
      let value: string = dictionary[locale][key] ?? dictionary["pt-BR"][key] ?? key;
      if (vars) {
        for (const [name, replacement] of Object.entries(vars)) {
          value = value.replace(`{${name}}`, String(replacement));
        }
      }
      return value;
    },
    [locale],
  );

  const value = useMemo(() => ({ locale, setLocale, t }), [locale, setLocale, t]);
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nValue {
  const context = useContext(I18nContext);
  if (!context) throw new Error("useI18n must be used inside I18nProvider");
  return context;
}

export function pickLocalized(locale: Locale, pt: string, en: string) {
  return locale === "pt-BR" ? pt : en;
}
