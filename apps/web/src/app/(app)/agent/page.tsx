"use client";

import { AlertTriangle, CheckCircle2, CircleDashed, Loader2, Play, Send, ShieldAlert, XCircle } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { PageHeader } from "@/components/page-header";
import { Badge, RiskBadge, SeverityBadge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Empty } from "@/components/ui/empty";
import { Input, Textarea } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import {
  api,
  type Approval,
  type ChatMessage,
  type Me,
  type RunDetail,
  type RunStep,
  type Scenario,
  type StageUsage,
  type SessionSummary,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { formatMoney, formatMs, formatNumber, formatRelative } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { useRunStream } from "@/lib/sse";
import { cn } from "@/lib/utils";

const TERMINAL = new Set(["completed", "escalated", "failed", "blocked", "awaiting_user"]);

interface TimelineItem {
  key: string;
  node?: string;
  agent?: string;
  status: string;
  title: string;
  detail?: string;
  latencyMs?: number;
  kind: "step" | "tool" | "policy" | "approval" | "verification" | "run";
}

export default function AgentPage() {
  const { t, locale } = useI18n();
  const { user } = useAuth();
  const searchParams = useSearchParams();

  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(searchParams.get("session"));
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [runId, setRunId] = useState<string | null>(null);
  const [detail, setDetail] = useState<RunDetail | null>(null);
  const [selectedNode, setSelectedNode] = useState<string | null>(null);
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [draft, setDraft] = useState("");
  const [fault, setFault] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [approvalNote, setApprovalNote] = useState("");
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const { events, state: streamState } = useRunStream(runId);

  const loadSessions = useCallback(async () => {
    const page = await api.sessions();
    setSessions(page.items);
    if (!sessionId && page.items.length > 0) setSessionId(page.items[0].id);
  }, [sessionId]);

  useEffect(() => {
    void loadSessions().catch(() => undefined);
    api.scenarios().then((payload) => setScenarios(payload.scenarios)).catch(() => undefined);
  }, [loadSessions]);

  const loadSession = useCallback(async (id: string) => {
    const payload = await api.session(id);
    setMessages(payload.messages);
    const lastRun = payload.runs[0] as { id?: string } | undefined;
    if (lastRun?.id) {
      setRunId(lastRun.id);
      setDetail(await api.run(lastRun.id));
    } else {
      setRunId(null);
      setDetail(null);
    }
  }, []);

  useEffect(() => {
    if (sessionId) void loadSession(sessionId).catch((cause) => setError(String(cause)));
  }, [sessionId, loadSession]);

  // Poll the run while it is not terminal so the timeline and approvals stay fresh.
  useEffect(() => {
    if (!runId) return;
    let cancelled = false;
    const interval = window.setInterval(async () => {
      try {
        const next = await api.run(runId);
        if (cancelled) return;
        setDetail(next);
        if (TERMINAL.has(next.run.status)) {
          window.clearInterval(interval);
          if (sessionId) await loadSession(sessionId);
        } else if (next.run.status === "awaiting_approval") {
          window.clearInterval(interval);
        }
      } catch {
        /* transient */
      }
    }, 1500);
    return () => {
      cancelled = true;
      window.clearInterval(interval);
    };
  }, [runId, sessionId, loadSession]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length, events.length]);

  const pendingApproval = useMemo(
    () => detail?.approvals.find((approval) => approval.status === "pending") ?? null,
    [detail],
  );

  const timeline = useMemo<TimelineItem[]>(() => {
    const items: TimelineItem[] = [];
    for (const step of detail?.steps ?? []) {
      items.push({
        key: `step-${step.seq}`,
        node: step.node,
        agent: step.agent,
        status: step.status,
        title: step.node.replaceAll("_", " "),
        detail: step.summary,
        latencyMs: step.latency_ms,
        kind: "step",
      });
    }
    for (const call of detail?.tool_calls ?? []) {
      items.push({
        key: `tool-${call.id}`,
        status: call.status,
        title: `${call.tool}`,
        detail: call.error ?? (call.result ? JSON.stringify(call.result).slice(0, 220) : undefined),
        kind: "tool",
      });
    }
    const runState = detail?.run.state ?? {};
    const policy = runState.policy as { decision?: string; risk?: string; rule_ids?: string[] } | undefined;
    if (policy?.decision) {
      items.push({
        key: "policy",
        status: policy.decision,
        title: `${t("agent.policy")}: ${policy.decision} (${policy.risk ?? "—"})`,
        detail: (policy.rule_ids ?? []).join(", "),
        kind: "policy",
      });
    }
    const verification = runState.verification as
      | { passed?: boolean; summary?: string }
      | undefined;
    if (verification) {
      items.push({
        key: "verification",
        status: verification.passed ? "ok" : "failed",
        title: t("agent.verification"),
        detail: verification.summary,
        kind: "verification",
      });
    }
    for (const approval of detail?.approvals ?? []) {
      items.push({
        key: `approval-${approval.id}`,
        status: approval.status,
        title: `${t("agent.approval")}: ${approval.tool} · ${approval.risk}`,
        detail: approval.reason,
        kind: "approval",
      });
    }
    const evidence = (runState.evidence as { doc_key?: string; title?: string }[] | undefined) ?? [];
    for (const [index, item] of evidence.slice(0, 4).entries()) {
      items.push({
        key: `evidence-${index}`,
        status: "read",
        title: item.title ?? item.doc_key ?? "evidence",
        detail: item.doc_key,
        kind: "step",
      });
    }
    return items.reverse();
  }, [detail, t]);

  async function ensureSession(): Promise<string> {
    if (sessionId) return sessionId;
    const created = await api.createSession(draft.slice(0, 60) || undefined);
    setSessions((current) => [created, ...current]);
    setSessionId(created.id);
    return created.id;
  }

  async function send() {
    if (!draft.trim() || busy) return;
    setBusy(true);
    setError(null);
    const text = draft.trim();
    try {
      let id = await ensureSession();
      try {
        const accepted = await api.sendMessage(id, text, { fault: fault || null });
        setDraft("");
        setRunId(accepted.run_id);
        setDetail(await api.run(accepted.run_id));
        await loadSession(id);
      } catch (cause) {
        // A closed conversation cannot accept messages: open a new one and retry once.
        const closed = cause instanceof Error && /session.*closed|session_closed/i.test(cause.message);
        if (!closed) throw cause;
        const created = await api.createSession(text.slice(0, 60));
        setSessions((current) => [created, ...current]);
        setSessionId(created.id);
        id = created.id;
        const accepted = await api.sendMessage(id, text, { fault: fault || null });
        setDraft("");
        setRunId(accepted.run_id);
        setDetail(await api.run(accepted.run_id));
        await loadSession(id);
      }
      await loadSessions();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  }

  async function decide(approval: Approval, decision: "approved" | "rejected") {
    setBusy(true);
    try {
      await api.decide(approval.id, decision, approvalNote || undefined);
      setApprovalNote("");
      setDetail(await api.run(approval.run_id));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(false);
    }
  }

  async function newSession() {
    const created = await api.createSession();
    setSessions((current) => [created, ...current]);
    setSessionId(created.id);
    setMessages([]);
    setDetail(null);
    setRunId(null);
  }

  const canDecide = Boolean(user?.permissions.includes("approval:decide"));
  const runState = detail?.run.state ?? {};
  const injection = runState.injection as { detected?: boolean; categories?: string[] } | undefined;

  return (
    <div className="space-y-4">
      <PageHeader
        title={t("agent.title")}
        subtitle={t("agent.subtitle")}
        actions={
          <>
            <Select
              value={sessionId ?? ""}
              onChange={setSessionId}
              ariaLabel="session"
              className="max-w-[220px]"
              options={[
                ...(sessions.length === 0 ? [{ value: "", label: t("common.empty") }] : []),
                ...sessions.map((session) => ({ value: session.id, label: session.title.slice(0, 40) })),
              ]}
            />
            <Button variant="outline" size="sm" onClick={newSession}>
              {t("action.newSession")}
            </Button>
          </>
        }
      />

      {error ? (
        <Card className="border-destructive/40">
          <CardContent className="flex items-center gap-2 p-3 text-xs text-destructive">
            <AlertTriangle className="h-4 w-4" />
            {error}
          </CardContent>
        </Card>
      ) : null}

      <div className="grid gap-3 lg:grid-cols-[1.1fr_1fr]">
        <Card className="flex min-h-[520px] flex-col">
          <CardHeader className="flex-row items-center justify-between border-b border-border">
            <div>
              <CardTitle>{t("agent.title")}</CardTitle>
              <CardDescription>
                {detail ? (
                  <span className="flex items-center gap-1.5">
                    <StatusBadge status={detail.run.status} />
                    {detail.run.trace_id ? (
                      <code className="text-[10px] text-muted-foreground">
                        trace {String(detail.run.trace_id).slice(0, 12)}
                      </code>
                    ) : null}
                  </span>
                ) : (
                  t("agent.noRun")
                )}
              </CardDescription>
            </div>
            <span
              className={cn(
                "flex items-center gap-1 text-[10px]",
                streamState === "open" ? "text-success" : "text-muted-foreground",
              )}
              title={
                streamState === "open"
                  ? t("agent.sseConnected")
                  : detail && TERMINAL.has(detail.run.status)
                    ? "run finished"
                    : t("agent.reconnecting")
              }
            >
              <span
                className={cn(
                  "inline-block h-1.5 w-1.5 rounded-full",
                  streamState === "open" ? "animate-pulse-ring bg-success" : "bg-muted-foreground",
                )}
              />
              SSE
            </span>
          </CardHeader>

          <CardContent className="flex-1 space-y-3 overflow-y-auto p-4 scrollbar-thin">
            {messages.length === 0 ? (
              <Empty label={t("agent.noRun")} />
            ) : (
              messages.map((message) => (
                <div
                  key={message.id}
                  className={cn(
                    "max-w-[92%] rounded-lg px-3 py-2 text-xs leading-relaxed",
                    message.role === "user"
                      ? "ml-auto bg-primary text-primary-foreground"
                      : "bg-muted text-foreground",
                  )}
                >
                  <p className="whitespace-pre-wrap">{message.content}</p>
                  <p
                    className={cn(
                      "mt-1 text-[10px]",
                      message.role === "user" ? "text-primary-foreground/70" : "text-muted-foreground",
                    )}
                  >
                    {formatRelative(message.created_at, locale)}
                  </p>
                </div>
              ))
            )}
            <div ref={bottomRef} />
          </CardContent>

          <div className="space-y-2 border-t border-border p-3">
            <div className="flex flex-wrap gap-1">
              {scenarios.map((scenario) => (
                <button
                  key={scenario.id}
                  type="button"
                  onClick={() =>
                    setDraft(locale === "pt-BR" ? scenario.sample_pt : scenario.sample_en)
                  }
                  className="rounded-full border border-border px-2 py-0.5 text-[10px] text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                  title={locale === "pt-BR" ? scenario.description_pt : scenario.description_en}
                >
                  {scenario.id} · {locale === "pt-BR" ? scenario.title_pt : scenario.title_en}
                </button>
              ))}
            </div>
            <Textarea
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              placeholder={t("agent.placeholder")}
              rows={2}
              onKeyDown={(event) => {
                if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
                  event.preventDefault();
                  void send();
                }
              }}
            />
            <div className="flex items-center gap-2">
              <Select
                value={fault}
                onChange={setFault}
                ariaLabel={t("agent.fault")}
                options={[
                  { value: "", label: `${t("agent.fault")}: ${t("agent.faultNone")}` },
                  { value: "provider", label: "provider" },
                  { value: "tool", label: "tool" },
                  { value: "timeout", label: "timeout" },
                  { value: "validation", label: "validation" },
                ]}
              />
              <Button size="sm" onClick={send} disabled={busy || !draft.trim()} className="ml-auto">
                {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}
                {t("action.send")}
              </Button>
            </div>
          </div>
        </Card>

        <div className="space-y-3">
          <Card>
            <CardHeader className="flex-row items-center justify-between">
              <div>
                <CardTitle>{t("agent.workflowState")}</CardTitle>
                <CardDescription>
                  {t("agent.currentNode")}: {detail?.run.current_node ?? "—"}
                </CardDescription>
              </div>
              {detail ? <StatusBadge status={detail.run.status} /> : null}
            </CardHeader>
            <CardContent className="space-y-2">
              <div className="grid grid-cols-2 gap-2 text-[11px]">
                <StateRow label="Intent" value={String(runState.intent ?? "—")} />
                <StateRow label={t("common.severity")} value={String(runState.severity ?? "—")} />
                <StateRow label={t("agent.policy")} value={String(runState.policy_decision ?? "—")} />
                <StateRow label="Iterações" value={String(detail?.run.iterations ?? "—")} />
              </div>

              {injection?.detected ? (
                <div className="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/5 p-2 text-[11px] text-destructive">
                  <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span>
                    Prompt injection detectado: {(injection.categories ?? []).join(", ")}. Nenhuma
                    ação foi executada.
                  </span>
                </div>
              ) : null}

              {Array.isArray(runState.evidence) && runState.evidence.length > 0 ? (
                <div>
                  <p className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
                    {t("agent.evidence")}
                  </p>
                  <ul className="space-y-1">
                    {(runState.evidence as { doc_key?: string; title?: string; score?: number }[])
                      .slice(0, 4)
                      .map((item, index) => (
                        <li key={`${item.doc_key}-${index}`} className="flex items-center justify-between gap-2 text-[10px]">
                          <span className="truncate">{item.title ?? item.doc_key}</span>
                          <Badge variant="neutral">{item.doc_key}</Badge>
                        </li>
                      ))}
                  </ul>
                </div>
              ) : null}

              {detail?.run.error ? (
                <p className="rounded-md bg-destructive/10 p-2 text-[11px] text-destructive">
                  {detail.run.error}
                </p>
              ) : null}
            </CardContent>
          </Card>

          {pendingApproval ? (
            <Card className="border-warning/50">
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <ShieldAlert className="h-4 w-4 text-warning" />
                  {t("agent.approval")}: {pendingApproval.tool}
                </CardTitle>
                <CardDescription>{pendingApproval.reason}</CardDescription>
              </CardHeader>
              <CardContent className="space-y-2">
                <div className="flex flex-wrap gap-1">
                  <RiskBadge risk={pendingApproval.risk} />
                  <Badge variant="neutral">
                    {t("governance.expiresAt")} {formatRelative(pendingApproval.expires_at, locale)}
                  </Badge>
                </div>
                <pre className="max-h-24 overflow-auto rounded-md bg-muted p-2 text-[10px]">
                  {JSON.stringify(pendingApproval.args, null, 2)}
                </pre>
                {canDecide ? (
                  <>
                    <Input
                      value={approvalNote}
                      onChange={(event) => setApprovalNote(event.target.value)}
                      placeholder={t("governance.note")}
                    />
                    <div className="flex gap-2">
                      <Button
                        size="sm"
                        variant="success"
                        onClick={() => decide(pendingApproval, "approved")}
                        disabled={busy}
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        {t("action.approve")}
                      </Button>
                      <Button
                        size="sm"
                        variant="destructive"
                        onClick={() => decide(pendingApproval, "rejected")}
                        disabled={busy}
                      >
                        <XCircle className="h-3.5 w-3.5" />
                        {t("action.reject")}
                      </Button>
                    </div>
                  </>
                ) : (
                  <p className="text-[11px] text-muted-foreground">
                    Aguardando decisão de um approver (segregação de funções).
                  </p>
                )}
              </CardContent>
            </Card>
          ) : null}

          {detail && selectedNode ? (
            <NodeInspector
              step={detail.steps.find((item) => item.node === selectedNode)}
              usage={
                detail.usage_by_stage?.[
                  detail.stage_of_node?.[selectedNode] ?? ""
                ] ?? null
              }
              traceId={detail.run.trace_id}
              model={detail.run.state?.model as string | undefined}
            />
          ) : null}

          <Card>
            <CardHeader>
              <CardTitle>{t("agent.timeline")}</CardTitle>
              <CardDescription>
                {timeline.length} eventos · {events.length} recebidos via SSE
              </CardDescription>
            </CardHeader>
            <CardContent className="max-h-[520px] space-y-3 overflow-y-auto scrollbar-thin">
              {detail && detail.steps.length > 0 ? (
                <div>
                  <p className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
                    Waterfall
                  </p>
                  <Waterfall
                    steps={detail.steps}
                    runStarted={detail.run.started_at}
                    onSelect={setSelectedNode}
                    selected={selectedNode}
                  />
                </div>
              ) : null}
              {timeline.length === 0 ? (
                <Empty label={t("agent.noRun")} />
              ) : (
                <ol className="space-y-2">
                  {timeline.map((item) => (
                    <li key={item.key} className="flex gap-2">
                      <TimelineIcon status={item.status} kind={item.kind} />
                      <div className="min-w-0 flex-1">
                        <div className="flex items-baseline justify-between gap-2">
                          <p className="truncate text-[11px] font-medium">{item.title}</p>
                          {item.latencyMs !== undefined ? (
                            <span className="shrink-0 text-[10px] tabular-nums text-muted-foreground">
                              {formatMs(item.latencyMs)}
                            </span>
                          ) : null}
                        </div>
                        {item.agent ? (
                          <p className="text-[10px] uppercase tracking-wide text-muted-foreground">
                            {item.agent}
                          </p>
                        ) : null}
                        {item.detail ? (
                          <p className="mt-0.5 break-words text-[10px] leading-relaxed text-muted-foreground">
                            {item.detail}
                          </p>
                        ) : null}
                      </div>
                    </li>
                  ))}
                </ol>
              )}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}

function NodeInspector({
  step,
  usage,
  traceId,
  model,
}: {
  step?: RunStep;
  usage: StageUsage | null;
  traceId: string | null;
  model?: string;
}) {
  if (!step) return null;
  const detail = step.detail ?? {};
  const policy = (detail.policy ?? {}) as Record<string, unknown>;
  const tools = (detail.tools ?? detail.tool ?? null) as unknown;
  const sanitized = JSON.stringify(detail).slice(0, 1200);
  const rows: { label: string; value: string; tone?: "real" | "sim" }[] = [
    { label: "Nó", value: step.node },
    { label: "Agente", value: step.agent },
    { label: "Status", value: step.status },
    { label: "Responsabilidade", value: step.summary || "—" },
    { label: "Duração", value: formatMs(step.latency_ms) },
    {
      label: "Modelo",
      value: usage?.model ?? model ?? "não registrado",
      tone: usage?.model?.includes("simulated") ? "sim" : "real",
    },
    {
      label: "Tokens",
      value: usage ? `${formatNumber(usage.tokens, "pt-BR")} (${formatNumber(usage.prompt_tokens, "pt-BR")} in / ${formatNumber(usage.completion_tokens, "pt-BR")} out)` : "—",
    },
    { label: "Custo", value: usage ? formatMoney(usage.cost_usd, "pt-BR") : "—" },
    {
      label: "Política",
      value: policy.decision ? `${policy.decision} (${policy.risk ?? "-"})` : "—",
    },
    { label: "Ferramentas", value: tools ? JSON.stringify(tools).slice(0, 160) : "nenhuma neste nó" },
    { label: "Trace ID", value: traceId ?? "—" },
  ];
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-sm">Nó selecionado: {step.node}</CardTitle>
        <CardDescription>
          Entrada e saída sanitizadas (sem prompt, sem raciocínio interno). Valores em
          {" "}
          <span className="font-medium">simulado</span> quando o provider é simulado.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="grid gap-2 md:grid-cols-2">
          {rows.map((row) => (
            <div key={row.label} className="flex items-baseline justify-between gap-2 rounded-md border border-border px-2 py-1">
              <span className="text-[11px] text-muted-foreground">{row.label}</span>
              <span className="text-right text-[11px] font-medium">
                {row.value}
                {row.tone === "sim" ? (
                  <Badge variant="warning" className="ml-1">simulado</Badge>
                ) : null}
              </span>
            </div>
          ))}
        </div>
        <div>
          <p className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
            Detalhe sanitizado
          </p>
          <pre className="max-h-40 overflow-auto rounded-md border border-border bg-muted/40 p-2 text-[10px] leading-relaxed">
{sanitized}
          </pre>
        </div>
      </CardContent>
    </Card>
  );
}

function Waterfall({
  steps,
  runStarted,
  onSelect,
  selected,
}: {
  steps: RunStep[];
  runStarted: string;
  onSelect?: (node: string) => void;
  selected?: string | null;
}) {
  if (steps.length === 0) return null;
  const start = new Date(runStarted).getTime();
  const spans = steps.map((step) => {
    const offset = Math.max(0, new Date(step.started_at).getTime() - start);
    return { node: step.node, agent: step.agent, offset, duration: Math.max(1, step.latency_ms) };
  });
  const total = Math.max(
    ...spans.map((item) => item.offset + item.duration),
    1,
  );
  return (
    <ol className="space-y-1">
      {spans.map((item, index) => (
        <li
          key={`${item.node}-${index}`}
          onClick={() => onSelect?.(item.node)}
          className={`flex items-center gap-2 rounded px-1 text-[10px] ${
            onSelect ? "cursor-pointer hover:bg-accent/60" : ""
          } ${selected === item.node ? "bg-accent" : ""}`}
        >
          <span className="w-32 shrink-0 truncate text-muted-foreground">
            {item.node.replaceAll("_", " ")}
          </span>
          <span className="relative h-3 flex-1 overflow-hidden rounded bg-muted/60">
            <span
              className="absolute inset-y-0 rounded bg-primary/70"
              style={{
                left: `${(item.offset / total) * 100}%`,
                width: `${Math.max(1.5, (item.duration / total) * 100)}%`,
              }}
            />
          </span>
          <span className="w-14 shrink-0 text-right tabular-nums text-muted-foreground">
            {item.duration} ms
          </span>
        </li>
      ))}
    </ol>
  );
}

function StateRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-md border border-border px-2 py-1.5">
      <p className="text-[9px] uppercase tracking-wide text-muted-foreground">{label}</p>
      <p className="truncate font-medium">{value}</p>
    </div>
  );
}

function TimelineIcon({ status, kind }: { status: string; kind: TimelineItem["kind"] }) {
  if (status === "error" || status === "failed" || status === "denied" || status === "rejected") {
    return <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-destructive" />;
  }
  if (status === "ok" || status === "approved" || status === "allow" || status === "completed") {
    return <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-success" />;
  }
  if (status === "pending" || status === "running" || status === "require_approval") {
    return <CircleDashed className="mt-0.5 h-3.5 w-3.5 shrink-0 animate-pulse-ring text-warning" />;
  }
  if (kind === "tool") return <Play className="mt-0.5 h-3.5 w-3.5 shrink-0 text-primary" />;
  return <CircleDashed className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted-foreground" />;
}
