"use client";

import { Calculator, Loader2, RefreshCw, TrendingUp } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { MetricCard } from "@/components/metric-card";
import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { api, type DashboardSummary, type FinOpsSummary } from "@/lib/api";
import { formatMoney, formatMs, formatNumber, formatPercent } from "@/lib/format";
import { useI18n } from "@/lib/i18n";

const copy = {
  "pt-BR": {
    title: "Business Impact",
    subtitle:
      "Valor de negócio do AESA: o que foi medido no ambiente, o que é estimado e o que é projeção.",
    refresh: "Atualizar",
    measured: "Medido no ambiente",
    assumptions: "Premissas (ajustáveis)",
    scenarios: "Cenários",
    tickets: "Chamados recebidos",
    resolved: "Resolvidos automaticamente",
    escalated: "Escalonados",
    resolutionRate: "Taxa de resolução automática",
    avgTime: "Tempo médio de resolução",
    costPerTicket: "Custo de inferência por chamado",
    tokens: "Tokens consumidos",
    humanCost: "Custo humano evitado por chamado",
    monthlyTickets: "Chamados por mês",
    analystHour: "Custo/hora do analista (US$)",
    humanMinutes: "Tempo humano por chamado (min)",
    automation: "Automação esperada (%)",
    inputPrice: "Preço entrada (US$/1M tokens)",
    outputPrice: "Preço saída (US$/1M tokens)",
    infra: "Infraestrutura mensal (US$)",
    scenario: "Cenário",
    automationUsed: "Automação aplicada",
    hoursSaved: "Horas economizadas/mês",
    savings: "Economia operacional/mês",
    netSavings: "Economia líquida/mês",
    roi: "ROI sobre IA + infra",
    costBasisMeasured: "base do custo por chamado: medido no provider",
    costBasisEstimated: "base do custo por chamado: estimado (tokens medidos × preço assumido)",
    roiNote:
      "ROI aqui é (economia líquida) / (custo de IA + infraestrutura). Não inclui supervisão humana nem custo de engenharia — é indicador de ordem de grandeza, não business case aprovado.",
    conservative: "Conservador",
    balanced: "Intermediário",
    optimistic: "Otimista",
    labelMeasured: "medido",
    labelEstimated: "estimado",
    labelProjected: "projetado",
    disclaimer:
      "Tempo médio e custo por chamado vêm das execuções reais do ambiente (LLM simulado). Horas economizadas e ROI são projeções sob as premissas acima — não são resultados financeiros auditados.",
    empty: "Sem dados suficientes no período. Rode alguns chamados para popular a base.",
    method:
      "Método: economia = chamados/mês × automação × (tempo humano/60) × custo/hora. Custo de IA = chamados/mês × automação × custo medido por chamado. ROI = (economia líquida) / (custo de IA + infraestrutura).",
  },
  "en-US": {
    title: "Business Impact",
    subtitle:
      "AESA business value: what was measured in the environment, what is estimated and what is projected.",
    refresh: "Refresh",
    measured: "Measured in the environment",
    assumptions: "Assumptions (adjustable)",
    scenarios: "Scenarios",
    tickets: "Tickets received",
    resolved: "Resolved autonomously",
    escalated: "Escalated",
    resolutionRate: "Autonomous resolution rate",
    avgTime: "Average resolution time",
    costPerTicket: "Inference cost per ticket",
    tokens: "Tokens consumed",
    humanCost: "Human cost avoided per ticket",
    monthlyTickets: "Tickets per month",
    analystHour: "Analyst cost/hour (US$)",
    humanMinutes: "Human time per ticket (min)",
    automation: "Expected automation (%)",
    inputPrice: "Input price (US$/1M tokens)",
    outputPrice: "Output price (US$/1M tokens)",
    infra: "Monthly infrastructure (US$)",
    scenario: "Scenario",
    automationUsed: "Automation applied",
    hoursSaved: "Hours saved/month",
    savings: "Operational savings/month",
    netSavings: "Net savings/month",
    roi: "ROI over AI + infra",
    costBasisMeasured: "cost per ticket basis: measured at the provider",
    costBasisEstimated: "cost per ticket basis: estimated (measured tokens × assumed price)",
    roiNote:
      "ROI here is (net savings) / (AI cost + infrastructure). It excludes human supervision and engineering cost — an order-of-magnitude indicator, not an approved business case.",
    conservative: "Conservative",
    balanced: "Intermediate",
    optimistic: "Optimistic",
    labelMeasured: "measured",
    labelEstimated: "estimated",
    labelProjected: "projected",
    disclaimer:
      "Average time and cost per ticket come from real runs in this environment (simulated LLM). Hours saved and ROI are projections under the assumptions above — not audited financials.",
    empty: "Not enough data in the period. Run a few tickets to populate the base.",
    method:
      "Method: savings = tickets/month × automation × (human min/60) × cost/hour. AI cost = tickets/month × automation × measured cost per ticket. ROI = net savings / (AI cost + infrastructure).",
  },
} as const;

type Assumptions = {
  monthlyTickets: number;
  analystHour: number;
  humanMinutes: number;
  automation: number;
  inputPrice: number;
  outputPrice: number;
  infra: number;
};

const DEFAULTS: Assumptions = {
  monthlyTickets: 2000,
  analystHour: 32,
  humanMinutes: 22,
  automation: 60,
  inputPrice: 3,
  outputPrice: 15,
  infra: 25,
};

export default function BusinessImpactPage() {
  const { t, locale } = useI18n();
  const c = copy[locale];
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [finops, setFinops] = useState<FinOpsSummary | null>(null);
  const [assumptions, setAssumptions] = useState<Assumptions>(DEFAULTS);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [dash, ops] = await Promise.all([api.dashboard(24 * 30), api.finops(30)]);
      setSummary(dash);
      setFinops(ops);
      setError(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const measured = useMemo(() => {
    const runs = summary?.runs_total ?? 0;
    const resolved = summary?.runs_completed ?? 0;
    const cost = finops?.total_cost_usd ?? 0;
    const tokens = summary?.tokens_total ?? 0;
    const perTicket = runs > 0 ? cost / runs : 0;
    const tokensPerTicket = runs > 0 ? tokens / runs : 0;
    // Com provider simulado o custo medido é zero. Em vez de exibir ROI infinito,
    // estimamos o custo a partir dos tokens realmente gastos e do preço assumido.
    const estimatedPerTicket =
      (tokensPerTicket * (assumptions.inputPrice * 0.7 + assumptions.outputPrice * 0.3)) / 1_000_000;
    return {
      runs,
      resolved,
      escalated: summary?.runs_escalated ?? 0,
      rate: summary?.autonomous_resolution_rate ?? 0,
      p50: summary?.p50_latency_ms ?? 0,
      p95: summary?.p95_latency_ms ?? 0,
      cost,
      tokens,
      perTicket,
      tokensPerTicket,
      estimatedPerTicket,
      costBasis: perTicket > 0 ? "medido" : "estimado",
      humanCost: (assumptions.humanMinutes / 60) * assumptions.analystHour,
    };
  }, [summary, finops, assumptions]);

  const scenarios = useMemo(() => {
    // A automação medida no ambiente é a âncora; os cenários afastam-se dela.
    const anchor = measured.rate > 0 ? measured.rate : assumptions.automation / 100;
    const rows = [
      { key: c.conservative, factor: 0.7 },
      { key: c.balanced, factor: 1 },
      { key: c.optimistic, factor: 1.25 },
    ];
    return rows.map(({ key, factor }) => {
      const automation = Math.min(0.95, anchor * factor);
      const ticketsAutomated = assumptions.monthlyTickets * automation;
      const hoursSaved = (ticketsAutomated * assumptions.humanMinutes) / 60;
      const savings = hoursSaved * assumptions.analystHour;
      const unitCost = measured.perTicket > 0 ? measured.perTicket : measured.estimatedPerTicket;
      const aiCost = ticketsAutomated * unitCost;
      const net = savings - aiCost - assumptions.infra;
      const roi = aiCost + assumptions.infra > 0 ? net / (aiCost + assumptions.infra) : 0;
      return { key, automation, ticketsAutomated, hoursSaved, savings, aiCost, net, roi };
    });
  }, [assumptions, measured, c]);

  function field(
    key: keyof Assumptions,
    label: string,
    step = "1",
    suffix?: string,
  ) {
    return (
      <label className="space-y-1 text-xs">
        <span className="font-medium">
          {label}
          {suffix ? <span className="text-muted-foreground"> {suffix}</span> : null}
        </span>
        <Input
          type="number"
          step={step}
          value={assumptions[key]}
          onChange={(event) =>
            setAssumptions({ ...assumptions, [key]: Number(event.target.value) || 0 })
          }
        />
      </label>
    );
  }

  return (
    <div className="space-y-4">
      <PageHeader
        title={c.title}
        subtitle={c.subtitle}
        actions={
          <Button variant="outline" onClick={() => void load()} disabled={loading}>
            {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
            {c.refresh}
          </Button>
        }
      />

      {error ? (
        <Card className="border-destructive/40">
          <CardContent className="py-3 text-xs text-destructive">{error}</CardContent>
        </Card>
      ) : null}

      <div className="flex items-center gap-2">
        <Badge variant="success">{c.labelMeasured}</Badge>
        <span className="text-xs text-muted-foreground">GET /api/v1/metrics/summary · /finops/summary</span>
      </div>

      <div className="grid gap-3 md:grid-cols-4">
        <MetricCard label={c.tickets} value={formatNumber(measured.runs, locale)} hint="runs_total" />
        <MetricCard
          label={c.resolved}
          value={formatNumber(measured.resolved, locale)}
          hint={`runs_completed · ${formatNumber(measured.escalated, locale)} ${c.escalated.toLowerCase()}`}
        />
        <MetricCard
          label={c.resolutionRate}
          value={formatPercent(measured.rate, locale)}
          hint="autonomous_resolution_rate"
        />
        <MetricCard label={c.avgTime} value={formatMs(measured.p95)} hint="p95 do run" />
        <MetricCard
          label={c.costPerTicket}
          value={formatMoney(measured.perTicket, locale)}
          hint={`${measured.costBasis === "medido" ? c.costBasisMeasured : c.costBasisEstimated} · ${formatMoney(measured.cost, locale)}`}
        />
        <MetricCard label={c.tokens} value={formatNumber(measured.tokens, locale)} hint="tokens_total" />
        <MetricCard
          label={c.humanCost}
          value={formatMoney(measured.humanCost, locale)}
          hint={`${assumptions.humanMinutes} min × ${formatMoney(assumptions.analystHour, locale)}/h`}
        />
        <MetricCard
          label={c.escalated}
          value={formatNumber(measured.escalated, locale)}
          hint={`escalation_rate ${formatPercent(summary?.escalation_rate ?? 0, locale)}`}
        />
      </div>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm">{c.assumptions}</CardTitle>
          <CardDescription>{c.method}</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-3 md:grid-cols-4">
          {field("monthlyTickets", c.monthlyTickets, "50")}
          {field("analystHour", c.analystHour, "1")}
          {field("humanMinutes", c.humanMinutes, "1")}
          {field("automation", c.automation, "5")}
          {field("inputPrice", c.inputPrice, "0.5")}
          {field("outputPrice", c.outputPrice, "0.5")}
          {field("infra", c.infra, "5")}
        </CardContent>
      </Card>

      <div className="flex items-center gap-2">
        <Badge variant="warning">{c.labelProjected}</Badge>
        <span className="text-xs text-muted-foreground">{c.scenarios}</span>
      </div>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="flex items-center gap-2 text-sm">
            <Calculator className="h-4 w-4" /> {c.scenarios}
          </CardTitle>
          <CardDescription>{c.disclaimer}</CardDescription>
        </CardHeader>
        <CardContent>
          <Table>
            <THead>
              <TR>
                <TH>{c.scenario}</TH>
                <TH>{c.automationUsed}</TH>
                <TH>{c.hoursSaved}</TH>
                <TH>{c.savings}</TH>
                <TH>{c.netSavings}</TH>
                <TH>{c.roi}</TH>
              </TR>
            </THead>
            <TBody>
              {scenarios.map((row) => (
                <TR key={row.key}>
                  <TD className="text-xs font-medium">{row.key}</TD>
                  <TD className="text-xs">{formatPercent(row.automation, locale)}</TD>
                  <TD className="text-xs">{formatNumber(row.hoursSaved, locale)}</TD>
                  <TD className="text-xs">{formatMoney(row.savings, locale)}</TD>
                  <TD className="text-xs">{formatMoney(row.net, locale)}</TD>
                  <TD className="text-xs">
                    <span className="inline-flex items-center gap-1">
                      <TrendingUp className="h-3.5 w-3.5" />
                      {row.roi.toFixed(2)}×
                    </span>
                  </TD>
                </TR>
              ))}
            </TBody>
          </Table>
        </CardContent>
      </Card>

      <p className="text-[11px] leading-relaxed text-muted-foreground">{c.roiNote}</p>

      {measured.runs === 0 ? (
        <Card>
          <CardContent className="py-3 text-xs text-muted-foreground">{c.empty}</CardContent>
        </Card>
      ) : null}
    </div>
  );
}
