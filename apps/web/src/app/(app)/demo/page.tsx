"use client";

import {
  AlertTriangle,
  BadgeCheck,
  CheckCircle2,
  Coins,
  FileSearch,
  Loader2,
  Play,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  Timer,
  Workflow,
  XCircle,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Empty } from "@/components/ui/empty";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { api, type ChatMessage, type RunDetail, type Scenario } from "@/lib/api";
import { formatMoney, formatMs, formatNumber } from "@/lib/format";
import { pickLocalized, useI18n } from "@/lib/i18n";

// Each scenario is driven by the role that is actually allowed to execute it, so
// one click works without the visitor switching accounts by hand.
const ROLE_BY_INTENT: Record<string, string> = {
  vpn_access: "employee",
  account_unlock: "support_agent",
  app_down: "sre",
  disk_full: "sre",
  security_violation: "employee",
  operational_failure: "sre",
};

const FAULTS = ["timeout", "tool", "validation", "provider"] as const;

const SETTLED = [
  "completed",
  "escalated",
  "failed",
  "blocked",
  "awaiting_approval",
  "awaiting_user",
];

interface DemoResult {
  scenario: Scenario;
  fault: string | null;
  runId: string;
  sessionId: string;
  detail: RunDetail;
  messages: ChatMessage[];
  latencyMs: number;
  actor: string;
  mode: string;
}

export default function DemoPage() {
  const { t, locale } = useI18n();
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [config, setConfig] = useState<{ llm_mode: string; llm_simulated: boolean } | null>(null);
  const [demo, setDemo] = useState<{ password: string; users: { email: string; role: string }[] }>();
  const [result, setResult] = useState<DemoResult | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [resetting, setResetting] = useState(false);

  useEffect(() => {
    api
      .scenarios()
      .then((payload) => setScenarios(payload.scenarios))
      .catch(() => undefined);
    api.config().then(setConfig).catch(() => undefined);
    api
      .demoUsers()
      .then((payload) => setDemo({ password: payload.password, users: payload.users }))
      .catch(() => undefined);
  }, []);

  const tokenFor = useCallback(
    async (role: string) => {
      const user = demo?.users.find((candidate) => candidate.role === role);
      if (!user || !demo) throw new Error(`no demo user for role ${role}`);
      const session = await api.login(user.email, demo.password);
      return { token: session.access_token, email: user.email };
    },
    [demo],
  );

  // `avoid` keeps polling while the run is in a state that is terminal for the
  // caller's purpose but still expected to change (approval pause → resume).
  async function poll(token: string, runId: string, avoid?: string) {
    const deadline = Date.now() + 120_000;
    let detail = await api.run(runId, token);
    const done = () => SETTLED.includes(detail.run.status) && detail.run.status !== avoid;
    while (!done() && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 400));
      detail = await api.run(runId, token);
    }
    return detail;
  }

  async function run(scenario: Scenario, fault: string | null = null) {
    setBusy(`${scenario.id}:${fault ?? "none"}`);
    setError(null);
    try {
      const role = ROLE_BY_INTENT[scenario.intent] ?? "support_agent";
      const { token, email } = await tokenFor(role);
      const prompt = pickLocalized(locale, scenario.sample_pt, scenario.sample_en);
      const created = await api.createSession(`${scenario.id} · ${prompt.slice(0, 48)}`, token);
      const started = Date.now();
      const accepted = await api.sendMessage(created.id, prompt, {
        scenario: scenario.id,
        fault,
        token,
      });
      const detail = await poll(token, accepted.run_id);
      const withMessages = await api.session(created.id, token);
      setResult({
        scenario,
        fault,
        runId: accepted.run_id,
        sessionId: created.id,
        detail,
        messages: withMessages.messages,
        latencyMs: Date.now() - started,
        actor: email,
        mode: config?.llm_simulated === false ? "real" : "simulated",
      });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  async function approve(approvalId: string) {
    if (!result) return;
    setBusy(`approve:${approvalId}`);
    setError(null);
    try {
      // Approvals enforce segregation of duties, so the demo switches to the
      // approver identity instead of letting the requester approve itself.
      const { token } = await tokenFor("approver");
      await api.decide(approvalId, "approved", "aprovado na demo", token);
      const detail = await poll(token, result.runId, "awaiting_approval");
      const withMessages = await api.session(result.sessionId, token);
      setResult({ ...result, detail, messages: withMessages.messages });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  async function reset() {
    setResetting(true);
    try {
      await api.resetDemo();
      setResult(null);
    } finally {
      setResetting(false);
    }
  }

  const state = (result?.detail.run.state ?? {}) as Record<string, unknown>;
  const verification = (state.verification ?? {}) as Record<string, unknown>;
  const checks = (verification.checks ?? []) as {
    check: string;
    passed: boolean;
    actual?: unknown;
  }[];
  const policy = (state.policy ?? {}) as Record<string, unknown>;
  const execution = (state.execution ?? {}) as Record<string, unknown>;
  const assistant = [...(result?.messages ?? [])].reverse().find((m) => m.role === "assistant");

  return (
    <div className="space-y-4">
      <PageHeader
        title={t("demo.title")}
        subtitle={t("demo.subtitle")}
        actions={
          <>
            <Badge variant={result?.mode === "real" ? "warning" : "secondary"}>
              {result?.mode === "real" ? t("demo.modeReal") : t("demo.modeSimulated")}
            </Badge>
            <Button variant="outline" size="sm" onClick={reset} disabled={resetting}>
              {resetting ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <RotateCcw className="h-3.5 w-3.5" />
              )}
              {t("action.reset")}
            </Button>
          </>
        }
      />

      {config && (
        <Card>
          <CardContent className="flex flex-wrap items-center gap-3 py-3 text-xs text-muted-foreground">
            <FileSearch className="h-4 w-4" />
            <span>
              {t("demo.modeLine")} <strong>{config.llm_mode}</strong>
            </span>
            <span>·</span>
            <span>{t("demo.resetScope")}</span>
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="text-sm">{t("demo.scenarios")}</CardTitle>
          <CardDescription>{t("demo.scenariosHint")}</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {scenarios.map((scenario) => {
            const role = ROLE_BY_INTENT[scenario.intent] ?? "support_agent";
            const running = busy === `${scenario.id}:none`;
            return (
              <div key={scenario.id} className="rounded-md border border-border/70 p-3">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <p className="text-sm font-medium">
                      {scenario.id} · {pickLocalized(locale, scenario.title_pt, scenario.title_en)}
                    </p>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {pickLocalized(locale, scenario.description_pt, scenario.description_en)}
                    </p>
                  </div>
                  <Badge variant="outline">{role}</Badge>
                </div>
                <p className="mt-2 rounded bg-muted/60 px-2 py-1 text-[11px] text-muted-foreground">
                  {pickLocalized(locale, scenario.sample_pt, scenario.sample_en)}
                </p>
                <p className="mt-1 text-[11px] text-muted-foreground">{scenario.expected}</p>
                <div className="mt-2 flex flex-wrap items-center gap-1">
                  <Button
                    size="sm"
                    onClick={() => run(scenario)}
                    disabled={Boolean(busy) || !demo}
                    className="h-7 px-2 text-xs"
                  >
                    {running ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Play className="h-3 w-3" />
                    )}
                    {t("demo.run")}
                  </Button>
                  {scenario.intent === "operational_failure" &&
                    FAULTS.map((fault) => (
                      <Button
                        key={fault}
                        size="sm"
                        variant="outline"
                        onClick={() => run(scenario, fault)}
                        disabled={Boolean(busy) || !demo}
                        className="h-7 px-2 text-[11px]"
                      >
                        {busy === `${scenario.id}:${fault}` && (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        )}
                        {t("demo.fault")} {fault}
                      </Button>
                    ))}
                </div>
              </div>
            );
          })}
        </CardContent>
      </Card>

      {error && (
        <Card className="border-destructive/40">
          <CardContent className="flex items-center gap-2 py-3 text-sm text-destructive">
            <AlertTriangle className="h-4 w-4" /> {error}
          </CardContent>
        </Card>
      )}

      {!result && !error && <Empty label={t("demo.noRun")} />}

      {result && (
        <div className="space-y-4">
          <div className="grid gap-3 md:grid-cols-4">
            <SummaryTile
              icon={BadgeCheck}
              label={t("demo.tileOutcome")}
              value={result.detail.run.status}
              hint={assistant ? t("demo.tileAnswered") : t("demo.tileNoAnswer")}
            />
            <SummaryTile
              icon={Timer}
              label={t("demo.tileLatency")}
              value={formatMs(result.latencyMs)}
              hint={`${result.detail.steps.length} ${t("demo.tileSteps")}`}
            />
            <SummaryTile
              icon={Coins}
              label={t("demo.tileTokens")}
              value={formatNumber(Number(state.tokens ?? 0), locale)}
              hint={`${t("demo.tileCost")} ${formatMoney(Number(state.cost_usd ?? 0), locale)}`}
            />
            <SummaryTile
              icon={ShieldCheck}
              label={t("demo.tilePolicy")}
              value={String(policy.decision ?? "n/a")}
              hint={`risk ${String(policy.risk ?? "n/a")}`}
            />
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle className="text-sm">{t("demo.conversation")}</CardTitle>
                <CardDescription>
                  {t("demo.actor")} <code>{result.actor}</code> · run{" "}
                  <code>{result.runId.slice(0, 8)}</code>
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-2 text-sm">
                {result.messages.map((message) => (
                  <div
                    key={message.id}
                    className={
                      message.role === "user"
                        ? "rounded-md bg-muted px-3 py-2"
                        : "rounded-md border border-border/70 px-3 py-2"
                    }
                  >
                    <p className="text-[11px] uppercase tracking-wide text-muted-foreground">
                      {message.role}
                    </p>
                    <p className="whitespace-pre-wrap">{message.content}</p>
                  </div>
                ))}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="text-sm">{t("demo.workflow")}</CardTitle>
                <CardDescription>{t("demo.workflowHint")}</CardDescription>
              </CardHeader>
              <CardContent>
                <Table>
                  <THead>
                    <TR>
                      <TH>#</TH>
                      <TH>{t("demo.node")}</TH>
                      <TH>status</TH>
                      <TH className="text-right">ms</TH>
                    </TR>
                  </THead>
                  <TBody>
                    {result.detail.steps.map((step) => (
                      <TR key={`${step.seq}-${step.node}`}>
                        <TD className="text-xs text-muted-foreground">{step.seq}</TD>
                        <TD className="text-xs">{step.node}</TD>
                        <TD>
                          <Badge
                            variant={
                              step.status === "ok" || step.status === "completed"
                                ? "success"
                                : step.status === "blocked"
                                  ? "warning"
                                  : step.status === "error"
                                    ? "destructive"
                                    : "secondary"
                            }
                          >
                            {step.status}
                          </Badge>
                        </TD>
                        <TD className="text-right text-xs">{formatNumber(step.latency_ms, locale)}</TD>
                      </TR>
                    ))}
                  </TBody>
                </Table>
              </CardContent>
            </Card>
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle className="text-sm">{t("demo.tools")}</CardTitle>
                <CardDescription>{t("demo.toolsHint")}</CardDescription>
              </CardHeader>
              <CardContent>
                {result.detail.tool_calls.length === 0 ? (
                  <p className="text-xs text-muted-foreground">{t("common.empty")}</p>
                ) : (
                  <Table>
                    <THead>
                      <TR>
                        <TH>{t("demo.tool")}</TH>
                        <TH>{t("demo.risk")}</TH>
                        <TH>status</TH>
                        <TH>{t("demo.result")}</TH>
                      </TR>
                    </THead>
                    <TBody>
                      {result.detail.tool_calls.map((call) => (
                        <TR key={call.id}>
                          <TD className="text-xs">{call.tool}</TD>
                          <TD>
                            <Badge variant={call.risk === "high" ? "destructive" : "outline"}>
                              {call.risk}
                            </Badge>
                          </TD>
                          <TD className="text-xs">{call.status}</TD>
                          <TD className="max-w-[220px] truncate text-xs text-muted-foreground">
                            {call.blocked_reason ?? call.error ?? JSON.stringify(call.result ?? {})}
                          </TD>
                        </TR>
                      ))}
                    </TBody>
                  </Table>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="text-sm">{t("demo.evidence")}</CardTitle>
                <CardDescription>{t("demo.evidenceHint")}</CardDescription>
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                {checks.length === 0 ? (
                  <p className="text-muted-foreground">{t("common.empty")}</p>
                ) : (
                  checks.map((check) => (
                    <div key={check.check} className="flex items-center gap-2">
                      {check.passed ? (
                        <CheckCircle2 className="h-3.5 w-3.5 text-success" />
                      ) : (
                        <XCircle className="h-3.5 w-3.5 text-destructive" />
                      )}
                      <span className="font-medium">{check.check}</span>
                      <span className="text-muted-foreground">{String(check.actual ?? "")}</span>
                    </div>
                  ))
                )}
                {execution.summary ? (
                  <p className="rounded bg-muted px-2 py-1">{String(execution.summary)}</p>
                ) : null}
                {result.detail.run.trace_id && (
                  <p className="text-muted-foreground">
                    trace <code>{result.detail.run.trace_id.slice(0, 16)}</code>
                  </p>
                )}
              </CardContent>
            </Card>
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle className="text-sm">{t("demo.approval")}</CardTitle>
                <CardDescription>{t("demo.approvalHint")}</CardDescription>
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                {result.detail.approvals.length === 0 ? (
                  <p className="text-muted-foreground">{t("demo.noApproval")}</p>
                ) : (
                  result.detail.approvals.map((approval) => (
                    <div key={approval.id} className="rounded border border-border/70 px-2 py-1.5">
                      <div className="flex items-center justify-between">
                        <span className="font-medium">{approval.tool}</span>
                        <Badge
                          variant={
                            approval.status === "approved"
                              ? "success"
                              : approval.status === "pending"
                                ? "warning"
                                : "secondary"
                          }
                        >
                          {approval.status}
                        </Badge>
                      </div>
                      <p className="mt-1 text-muted-foreground">
                        {approval.reason ?? ""} · {approval.risk}
                      </p>
                      {approval.status === "pending" && (
                        <Button
                          size="sm"
                          className="mt-2 h-7 px-2 text-[11px]"
                          onClick={() => approve(approval.id)}
                          disabled={Boolean(busy)}
                        >
                          {busy === `approve:${approval.id}` ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <CheckCircle2 className="h-3 w-3" />
                          )}
                          {t("demo.approveAndContinue")}
                        </Button>
                      )}
                    </div>
                  ))
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="text-sm">{t("demo.business")}</CardTitle>
                <CardDescription>{t("demo.businessHint")}</CardDescription>
              </CardHeader>
              <CardContent className="space-y-2 text-xs">
                <p className="text-sm">{String(state.resolution ?? assistant?.content ?? "—")}</p>
                <p className="text-muted-foreground">
                  {t("demo.incident")}: <code>{String(state.incident_ref ?? "—")}</code>
                </p>
                <p className="text-muted-foreground">
                  {t("demo.iterations")}: {formatNumber(result.detail.run.iterations, locale)} ·{" "}
                  {t("demo.state")}: <code>{result.detail.run.status}</code>
                </p>
                <p className="flex items-center gap-1 text-muted-foreground">
                  <Workflow className="h-3.5 w-3.5" />
                  {t("demo.modeLabel")}:{" "}
                  {result.mode === "real" ? t("demo.modeReal") : t("demo.modeSimulated")}
                  {result.fault ? ` · fault=${result.fault}` : ""}
                </p>
                {result.detail.run.status === "blocked" && (
                  <p className="flex items-center gap-1 text-warning">
                    <ShieldAlert className="h-3.5 w-3.5" /> {t("demo.blockedNote")}
                  </p>
                )}
              </CardContent>
            </Card>
          </div>
        </div>
      )}
    </div>
  );
}

function SummaryTile({
  icon: Icon,
  label,
  value,
  hint,
}: {
  icon: React.ComponentType<{ className?: string }>;
  label: string;
  value: string;
  hint: string;
}) {
  return (
    <Card>
      <CardContent className="space-y-1 py-3">
        <p className="flex items-center gap-1.5 text-[11px] uppercase tracking-wide text-muted-foreground">
          <Icon className="h-3.5 w-3.5" /> {label}
        </p>
        <p className="text-lg font-semibold">{value}</p>
        <p className="text-[11px] text-muted-foreground">{hint}</p>
      </CardContent>
    </Card>
  );
}
