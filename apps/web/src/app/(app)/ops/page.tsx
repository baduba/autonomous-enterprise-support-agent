"use client";

import { AlertTriangle, CircleDollarSign, Clock, Loader2 } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { BarList, LineChart } from "@/components/charts";
import { MetricCard } from "@/components/metric-card";
import { PageHeader } from "@/components/page-header";
import { StatusBadge } from "@/components/ui/badge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Empty } from "@/components/ui/empty";
import { Select } from "@/components/ui/select";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { api, type DashboardSummary, type OpsRuntime, type SessionSummary } from "@/lib/api";
import { can, useAuth } from "@/lib/auth";
import { useI18n } from "@/lib/i18n";
import { formatMoney, formatMs, formatNumber, formatPercent, formatRelative } from "@/lib/format";

export default function OpsPage() {
  const { t, locale } = useI18n();
  const { user } = useAuth();
  const allowed = can(user, "metrics:read");
  const [hours, setHours] = useState("24");
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [runtime, setRuntime] = useState<OpsRuntime | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!allowed) {
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const [metrics, sessionsPage, runtimeState] = await Promise.all([
        api.dashboard(Number(hours)),
        api.sessions(),
        // Runtime pode falhar por permissão ou Redis ausente sem derrubar o painel.
        api.opsRuntime().catch(() => null),
      ]);
      setSummary(metrics);
      setRuntime(runtimeState);
      setSessions(sessionsPage.items.slice(0, 8));
      setError(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoading(false);
    }
  }, [hours, allowed]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="space-y-4">
      <PageHeader
        title={t("ops.title")}
        subtitle={t("ops.subtitle")}
        actions={
          <>
            <Select
              value={hours}
              onChange={setHours}
              ariaLabel={t("ops.window")}
              options={[
                { value: "1", label: `1h` },
                { value: "24", label: `24h` },
                { value: "168", label: `7d` },
                { value: "720", label: `30d` },
              ]}
            />
            <Button variant="outline" size="sm" onClick={load} disabled={loading}>
              {loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
              {t("action.refresh")}
            </Button>
          </>
        }
      />

      {!allowed ? (
        <Card>
          <CardContent className="space-y-2 p-5">
            <p className="text-sm font-medium">Seu perfil não possui acesso ao Operations Center.</p>
            <p className="text-xs text-muted-foreground">
              Perfis operacionais (support_agent, sre, approver, auditor, admin) veem métricas de
              tenant. Você ainda pode abrir chamados pelo Live Agent.
            </p>
            <Button asChild size="sm" variant="outline">
              <Link href="/agent">Ir para o Live Agent</Link>
            </Button>
          </CardContent>
        </Card>
      ) : null}

      {error ? (
        <Card className="border-destructive/40">
          <CardContent className="flex items-center gap-2 p-4 text-xs text-destructive">
            <AlertTriangle className="h-4 w-4" />
            {error}
          </CardContent>
        </Card>
      ) : null}

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          label={t("ops.autonomousRate")}
          value={summary ? formatPercent(summary.autonomous_resolution_rate, locale) : "—"}
          hint={summary ? `${summary.runs_completed}/${summary.runs_total} runs` : undefined}
          tone="success"
        />
        <MetricCard
          label={t("ops.escalationRate")}
          value={summary ? formatPercent(summary.escalation_rate, locale) : "—"}
          hint={summary ? `${summary.runs_escalated} escalated` : undefined}
          tone={summary && summary.escalation_rate > 0.3 ? "warning" : "default"}
        />
        <MetricCard
          label={t("ops.toolSuccess")}
          value={summary ? formatPercent(summary.tool_success_rate, locale) : "—"}
          hint={summary ? `${summary.policy_blocks} policy blocks` : undefined}
        />
        <MetricCard
          label={t("ops.p95")}
          value={summary ? formatMs(summary.p95_latency_ms) : "—"}
          hint={summary ? `P50 ${formatMs(summary.p50_latency_ms)} · P99 ${formatMs(summary.p99_latency_ms)}` : undefined}
          icon={<Clock className="h-4 w-4 text-muted-foreground" />}
        />
        <MetricCard label={t("ops.sessions")} value={summary ? formatNumber(summary.sessions_total, locale) : "—"} hint={summary ? `${summary.sessions_active} ${t("ops.activeSessions").toLowerCase()}` : undefined} />
        <MetricCard label={t("ops.pendingApprovals")} value={summary ? formatNumber(summary.approvals_pending, locale) : "—"} tone={summary?.approvals_pending ? "warning" : "default"} />
        <MetricCard label={t("ops.openIncidents")} value={summary ? formatNumber(summary.incidents_open, locale) : "—"} />
        <MetricCard
          label={t("ops.cost")}
          value={summary ? formatMoney(summary.cost_usd_total, locale) : "—"}
          hint={summary ? `${formatNumber(summary.tokens_total, locale)} tokens` : undefined}
          icon={<CircleDollarSign className="h-4 w-4 text-muted-foreground" />}
        />
      </div>

      <div className="grid gap-3 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader className="flex-row items-center justify-between">
            <div>
              <CardTitle>{t("ops.runVolume")}</CardTitle>
              <CardDescription>{t("ops.window")}: {hours}h</CardDescription>
            </div>
            <Badge variant="neutral">{summary?.data_source ?? "—"}</Badge>
          </CardHeader>
          <CardContent>
            <LineChart
              label={t("ops.runVolume")}
              data={(summary?.timeseries ?? []).map((point) => ({
                label: point.ts.slice(11, 16),
                value: point.runs,
              }))}
            />
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>{t("ops.byScenario")}</CardTitle>
            <CardDescription>Cenários A–F</CardDescription>
          </CardHeader>
          <CardContent>
            <BarList
              data={Object.entries(summary?.by_scenario ?? {}).map(([label, value]) => ({
                label: label === "unclassified" ? "—" : label,
                value,
              }))}
            />
          </CardContent>
        </Card>
      </div>

      <div className="grid gap-3 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>{t("ops.recentSessions")}</CardTitle>
          </CardHeader>
          <CardContent>
            {sessions.length === 0 ? (
              <Empty label={t("common.empty")} />
            ) : (
              <Table>
                <THead>
                  <TR>
                    <TH>Sessão</TH>
                    <TH>{t("common.status")}</TH>
                    <TH>Cenário</TH>
                    <TH className="text-right">Criada</TH>
                  </TR>
                </THead>
                <TBody>
                  {sessions.map((session) => (
                    <TR key={session.id}>
                      <TD>
                        <Link
                          href={`/agent?session=${session.id}`}
                          className="text-xs font-medium hover:text-primary hover:underline"
                        >
                          {session.title}
                        </Link>
                      </TD>
                      <TD>
                        <StatusBadge status={session.status} />
                      </TD>
                      <TD className="text-xs text-muted-foreground">{session.scenario ?? "—"}</TD>
                      <TD className="text-right text-xs text-muted-foreground">
                        {formatRelative(session.created_at, locale)}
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
            <CardTitle>{t("ops.bySeverity")}</CardTitle>
            <CardDescription>P1 · P2 · P3 · P4</CardDescription>
          </CardHeader>
          <CardContent>
            <BarList
              data={["P1", "P2", "P3", "P4"].map((severity) => ({
                label: severity,
                value: summary?.by_severity?.[severity] ?? 0,
              }))}
            />
            <p className="mt-4 text-[10px] leading-relaxed text-muted-foreground">
              {t("observability.disclaimer")}
            </p>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm">Estado operacional em tempo real</CardTitle>
          <CardDescription>
            Fonte de cada número está declarada. Quando o dado não existe, aparece como
            indisponível em vez de zero.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-3 md:grid-cols-4">
            <MetricCard
              label="Workers ativos"
              value={runtime?.workers.instances ?? "—"}
              hint={
                runtime?.workers.instances == null
                  ? (runtime?.unavailable.workers ?? "sem dados")
                  : `${runtime.workers.concurrency_per_process} slots por worker`
              }
            />
            <MetricCard
              label="Capacidade de execução"
              value={runtime?.workers.capacity ?? "—"}
              hint={
                runtime?.workers.utilization != null
                  ? `utilização ${formatPercent(runtime.workers.utilization, locale)}`
                  : "slots simultâneos"
              }
            />
            <MetricCard
              label="Fila"
              value={runtime?.queue.queued ?? "—"}
              hint={`limite ${runtime?.queue.max_depth ?? "—"} · em execução ${runtime?.queue.running ?? "—"}`}
            />
            <MetricCard
              label="Espera na fila (p95)"
              value={
                runtime?.queue.wait.p95_seconds != null
                  ? `${runtime.queue.wait.p95_seconds.toFixed(2)} s`
                  : "—"
              }
              hint={
                runtime?.queue.wait.samples
                  ? `${runtime.queue.wait.samples} amostras`
                  : (runtime?.unavailable.queue_wait ?? "sem amostras")
              }
            />
            <MetricCard
              label="Dead-letter queue"
              value={runtime?.dlq.depth ?? "—"}
              hint={runtime?.unavailable.dlq ?? "itens aguardando intervenção"}
            />
            <MetricCard
              label="Workflows recuperados"
              value={runtime?.recovered_runs_total ?? "—"}
              hint={runtime?.unavailable.recovered_runs ?? "após queda de worker"}
            />
            <MetricCard
              label="Circuit breakers abertos"
              value={
                runtime
                  ? Object.values(runtime.circuits).filter((item) => item.open).length
                  : "—"
              }
              hint={
                runtime && Object.keys(runtime.circuits).length
                  ? Object.keys(runtime.circuits).join(", ")
                  : "nenhum provedor monitorado"
              }
            />
            <MetricCard
              label="Aprovações aguardando"
              value={runtime?.queue.awaiting_approval ?? "—"}
              hint="runs parados em aprovação humana"
            />
          </div>

          {runtime ? (
            <div className="space-y-3">
              <div className="flex flex-wrap gap-2">
                {Object.entries(runtime.components).map(([name, state]) => (
                  <Badge key={name} variant={state === "up" ? "success" : state === "disabled" ? "neutral" : "warning"}>
                    {name}: {state}
                  </Badge>
                ))}
              </div>
              {Object.keys(runtime.unavailable).length ? (
                <div className="rounded-md border border-warning/40 bg-warning/5 p-3 text-[11px] text-warning">
                  <p className="font-medium">Indicadores indisponíveis nesta execução</p>
                  <ul className="mt-1 list-inside list-disc space-y-0.5">
                    {Object.entries(runtime.unavailable).map(([key, reason]) => (
                      <li key={key}>
                        <code>{key}</code>: {reason}
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
              <Table>
                <THead>
                  <TR>
                    <TH>Indicador</TH>
                    <TH>Fonte</TH>
                  </TR>
                </THead>
                <TBody>
                  {Object.entries(runtime.sources).map(([key, source]) => (
                    <TR key={key}>
                      <TD className="text-xs font-medium">{key}</TD>
                      <TD className="text-[11px] text-muted-foreground">{source}</TD>
                    </TR>
                  ))}
                </TBody>
              </Table>
            </div>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}
