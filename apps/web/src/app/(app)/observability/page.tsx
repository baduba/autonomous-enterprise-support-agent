"use client";

import { Activity, AlertTriangle, Loader2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { BarList, LineChart } from "@/components/charts";
import { MetricCard } from "@/components/metric-card";
import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Empty } from "@/components/ui/empty";
import { Select } from "@/components/ui/select";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { api, type DashboardSummary, type FinOpsSummary } from "@/lib/api";
import { formatMoney, formatMs, formatNumber, formatPercent } from "@/lib/format";
import { useI18n } from "@/lib/i18n";

export default function ObservabilityPage() {
  const { t, locale } = useI18n();
  const [hours, setHours] = useState("24");
  const [dashboard, setDashboard] = useState<DashboardSummary | null>(null);
  const [finops, setFinops] = useState<FinOpsSummary | null>(null);
  const [runtime, setRuntime] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const payload = await api.overview(Number(hours));
      setDashboard(payload.dashboard);
      setFinops(payload.finops);
      setRuntime(payload.runtime);
      setError(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoading(false);
    }
  }, [hours]);

  useEffect(() => {
    void load();
  }, [load]);

  const budgetUsed = finops ? Math.min(1, finops.tenant_spend_usd_month / finops.budget_tenant_usd_month) : 0;

  return (
    <div className="space-y-4">
      <PageHeader
        title={t("observability.title")}
        subtitle={t("observability.subtitle")}
        actions={
          <>
            <Select
              value={hours}
              onChange={setHours}
              ariaLabel={t("ops.window")}
              options={[
                { value: "24", label: "24h" },
                { value: "168", label: "7d" },
                { value: "720", label: "30d" },
              ]}
            />
            <Button variant="outline" size="sm" onClick={load} disabled={loading}>
              {loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Activity className="h-3.5 w-3.5" />}
              {t("action.refresh")}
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

      <div className="flex flex-wrap items-center gap-2">
        <Badge variant="success">
          {t("observability.source")}: {dashboard?.data_source ?? "—"} ({t("common.real")})
        </Badge>
        <Badge variant="neutral">
          {t("observability.mode")}: {String(runtime?.llm_mode ?? "—")}
        </Badge>
        {runtime?.llm_simulated ? <Badge variant="warning">{t("common.simulatedLlm")}</Badge> : null}
        <Badge variant="neutral">
          {t("observability.queue")}: {formatNumber(Number(runtime?.queue_depth ?? 0), locale)}
        </Badge>
        <Badge variant="neutral">OTel: {runtime?.otel_enabled ? "on" : "off"}</Badge>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard label="Runs" value={formatNumber(dashboard?.runs_total ?? 0, locale)} hint={`${dashboard?.sessions_active ?? 0} sessões ativas`} />
        <MetricCard label="P95 / P99" value={dashboard ? `${formatMs(dashboard.p95_latency_ms)}` : "—"} hint={dashboard ? `P99 ${formatMs(dashboard.p99_latency_ms)}` : undefined} />
        <MetricCard label="Tokens" value={formatNumber(dashboard?.tokens_total ?? 0, locale)} hint={finops ? `${finops.simulated_requests} simuladas / ${finops.real_requests} reais` : undefined} />
        <MetricCard
          label={t("ops.cost")}
          value={finops ? formatMoney(finops.total_cost_usd, locale) : "—"}
          hint={
            finops
              ? `cache hit ${formatPercent(finops.cache_hit_rate, locale)} · ${formatMoney(finops.cost_per_resolved_incident_usd, locale)}/resolvido`
              : undefined
          }
          tone={finops?.soft_alert ? "warning" : "default"}
        />
      </div>

      <div className="grid gap-3 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>{t("ops.runVolume")}</CardTitle>
            <CardDescription>Execuções e custo por hora — telemetria real da aplicação</CardDescription>
          </CardHeader>
          <CardContent>
            <LineChart
              label="runs"
              secondaryLabel="cost (x1000 USD)"
              data={(dashboard?.timeseries ?? []).map((point) => ({
                label: point.ts.slice(11, 16),
                value: point.runs,
                secondary: Math.round(point.cost_usd * 1000),
              }))}
            />
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>{t("observability.budget")}</CardTitle>
            <CardDescription>
              {finops ? `${formatMoney(finops.tenant_spend_usd_month, locale)} / ${formatMoney(finops.budget_tenant_usd_month, locale)}` : "—"}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="h-2 w-full overflow-hidden rounded-full bg-muted">
              <div
                className={budgetUsed > 0.85 ? "h-full bg-destructive" : "h-full bg-primary"}
                style={{ width: `${Math.max(2, budgetUsed * 100)}%` }}
              />
            </div>
            <BarList
              data={(finops?.by_model ?? []).map((model) => ({ label: model.key, value: model.requests }))}
              unit="req"
            />
            <div className="space-y-1 border-t border-border pt-2 text-[10px] text-muted-foreground">
              <p>
                {t("observability.circuits")}:{" "}
                {runtime?.circuits && Object.keys(runtime.circuits as object).length > 0
                  ? JSON.stringify(runtime.circuits)
                  : "—"}
              </p>
            </div>
          </CardContent>
        </Card>
      </div>

      <div className="grid gap-3 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>{t("observability.models")}</CardTitle>
            <CardDescription>Uso e custo por modelo no período</CardDescription>
          </CardHeader>
          <CardContent>
            {!finops || finops.by_model.length === 0 ? (
              <Empty label={t("common.empty")} />
            ) : (
              <Table>
                <THead>
                  <TR>
                    <TH>Modelo</TH>
                    <TH className="text-right">Req</TH>
                    <TH className="text-right">Tokens</TH>
                    <TH className="text-right">{t("common.cost")}</TH>
                  </TR>
                </THead>
                <TBody>
                  {finops.by_model.map((model) => (
                    <TR key={model.key}>
                      <TD className="text-[11px]">{model.key}</TD>
                      <TD className="text-right text-[11px] tabular-nums">{formatNumber(model.requests, locale)}</TD>
                      <TD className="text-right text-[11px] tabular-nums">
                        {formatNumber(model.prompt_tokens + model.completion_tokens, locale)}
                      </TD>
                      <TD className="text-right text-[11px] tabular-nums">{formatMoney(model.cost_usd, locale)}</TD>
                    </TR>
                  ))}
                </TBody>
              </Table>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Custo por etapa e por ferramenta</CardTitle>
            <CardDescription>
              Atribuição a partir do uso real de tokens (não é medição direta do provedor).
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <BarList
              data={(finops?.by_stage ?? []).map((stage) => ({
                label: stage.key,
                value: Math.round(stage.cost_usd * 1_000_000) / 1_000_000,
              }))}
              unit="USD"
            />
            {finops && finops.tool_cost.length > 0 ? (
              <Table>
                <THead>
                  <TR>
                    <TH>{t("common.tool")}</TH>
                    <TH className="text-right">Runs</TH>
                    <TH className="text-right">USD/run</TH>
                  </TR>
                </THead>
                <TBody>
                  {finops.tool_cost.map((row) => (
                    <TR key={row.tool}>
                      <TD className="text-[11px]">{row.tool}</TD>
                      <TD className="text-right text-[11px] tabular-nums">{row.runs}</TD>
                      <TD className="text-right text-[11px] tabular-nums">
                        {formatMoney(row.cost_per_run_usd, locale)}
                      </TD>
                    </TR>
                  ))}
                </TBody>
              </Table>
            ) : (
              <Empty label={t("common.empty")} />
            )}
            <p className="text-[10px] text-muted-foreground">
              Iterações médias por resolução: {finops?.avg_agent_iterations ?? "—"} · quota de
              tokens por sessão: {finops?.token_quota ?? "—"}
            </p>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>{t("observability.projection")}</CardTitle>
            <CardDescription>{t("common.projection")}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2">
            {finops ? (
              <>
                <div className="grid grid-cols-2 gap-2 text-[11px]">
                  {Object.entries(finops.projected).map(([key, value]) => (
                    <div key={key} className="rounded-md border border-border px-2 py-1.5">
                      <p className="text-[9px] uppercase tracking-wide text-muted-foreground">{key}</p>
                      <p className="font-medium tabular-nums">
                        {key.includes("brl")
                          ? formatMoney(value, locale, "BRL")
                          : key.includes("usd")
                            ? formatMoney(value, locale)
                            : value}
                      </p>
                    </div>
                  ))}
                </div>
                <div>
                  <p className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
                    {t("observability.assumptions")}
                  </p>
                  <ul className="space-y-0.5 text-[10px] text-muted-foreground">
                    {Object.entries(finops.assumptions).map(([key, value]) => (
                      <li key={key} className="flex justify-between gap-2">
                        <span>{key}</span>
                        <span className="tabular-nums">{value}</span>
                      </li>
                    ))}
                  </ul>
                </div>
                <p className="rounded-md bg-muted p-2 text-[10px] leading-relaxed text-muted-foreground">
                  {t("observability.disclaimer")}
                </p>
              </>
            ) : (
              <Empty label={t("common.empty")} />
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
