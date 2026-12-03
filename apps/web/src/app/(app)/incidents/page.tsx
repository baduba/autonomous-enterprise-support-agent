"use client";

import { Loader2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { MetricCard } from "@/components/metric-card";
import { PageHeader } from "@/components/page-header";
import { SeverityBadge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Empty } from "@/components/ui/empty";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { api, type Incident } from "@/lib/api";
import { formatDateTime, formatNumber, formatRelative } from "@/lib/format";
import { useI18n } from "@/lib/i18n";

export default function IncidentsPage() {
  const { t, locale } = useI18n();
  const [incidents, setIncidents] = useState<Incident[]>([]);
  const [stats, setStats] = useState<{
    by_status: Record<string, number>;
    by_severity: Record<string, number>;
    sla_breached: number;
  } | null>(null);
  const [selected, setSelected] = useState<Incident | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [page, incidentStats] = await Promise.all([api.incidents(), api.incidentStats()]);
      setIncidents(page.items);
      setStats(incidentStats);
      setSelected((current) => current ?? page.items[0] ?? null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load().catch(() => undefined);
  }, [load]);

  const open = incidents.filter((incident) => ["open", "in_progress", "escalated"].includes(incident.status));
  const closed = incidents.filter((incident) => !["open", "in_progress", "escalated"].includes(incident.status));

  return (
    <div className="space-y-4">
      <PageHeader
        title={t("incidents.title")}
        subtitle={t("incidents.subtitle")}
        actions={
          <Button variant="outline" size="sm" onClick={load} disabled={loading}>
            {loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
            {t("action.refresh")}
          </Button>
        }
      />

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard label={t("ops.openIncidents")} value={formatNumber(open.length, locale)} tone="warning" />
        <MetricCard label="Resolvidos" value={formatNumber(closed.length, locale)} tone="success" />
        <MetricCard
          label="P1 + P2"
          value={formatNumber((stats?.by_severity?.P1 ?? 0) + (stats?.by_severity?.P2 ?? 0), locale)}
          tone="danger"
        />
        <MetricCard label={t("incidents.overdue")} value={formatNumber(stats?.sla_breached ?? 0, locale)} tone={stats?.sla_breached ? "danger" : "default"} />
      </div>

      <div className="grid gap-3 lg:grid-cols-[1.4fr_1fr]">
        <Card>
          <CardHeader>
            <CardTitle>{t("incidents.title")}</CardTitle>
            <CardDescription>{incidents.length} registros (espelho do service desk sandbox)</CardDescription>
          </CardHeader>
          <CardContent>
            <Tabs defaultValue="open">
              <TabsList>
                <TabsTrigger value="open">Abertos ({open.length})</TabsTrigger>
                <TabsTrigger value="closed">Encerrados ({closed.length})</TabsTrigger>
              </TabsList>
              <TabsContent value="open">
                <IncidentTable incidents={open} onSelect={setSelected} />
              </TabsContent>
              <TabsContent value="closed">
                <IncidentTable incidents={closed} onSelect={setSelected} />
              </TabsContent>
            </Tabs>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>{selected?.ref ?? "—"}</CardTitle>
            <CardDescription>{selected?.subject ?? t("common.empty")}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {selected ? (
              <>
                <div className="flex flex-wrap gap-1">
                  <SeverityBadge severity={selected.severity} />
                  <StatusBadge status={selected.status} />
                  {selected.assignee ? <span className="text-[10px] text-muted-foreground">@{selected.assignee}</span> : null}
                </div>
                <Field label="Descrição" value={selected.description || "—"} />
                <Field label={t("incidents.sla")} value={formatDateTime(selected.sla_due_at, locale)} />
                <Field label="Criado" value={formatRelative(selected.created_at, locale)} />
                {selected.resolution ? <Field label="Resolução" value={selected.resolution} /> : null}
                <div>
                  <p className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
                    {t("incidents.evidence")}
                  </p>
                  {selected.evidence.length === 0 ? (
                    <Empty label={t("common.empty")} />
                  ) : (
                    <pre className="max-h-40 overflow-auto rounded-md bg-muted p-2 text-[10px]">
                      {JSON.stringify(selected.evidence, null, 2)}
                    </pre>
                  )}
                </div>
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

function IncidentTable({
  incidents,
  onSelect,
}: {
  incidents: Incident[];
  onSelect: (incident: Incident) => void;
}) {
  const { t, locale } = useI18n();
  if (incidents.length === 0) return <Empty label={t("common.empty")} />;
  return (
    <Table>
      <THead>
        <TR>
          <TH>{t("incidents.ref")}</TH>
          <TH>{t("incidents.subject")}</TH>
          <TH>{t("common.severity")}</TH>
          <TH>{t("common.status")}</TH>
          <TH>{t("incidents.sla")}</TH>
        </TR>
      </THead>
      <TBody>
        {incidents.map((incident) => {
          const overdue =
            incident.sla_due_at !== null &&
            new Date(incident.sla_due_at).getTime() < Date.now() &&
            ["open", "in_progress", "escalated"].includes(incident.status);
          return (
            <TR key={incident.id} className="cursor-pointer" onClick={() => onSelect(incident)}>
              <TD className="font-mono text-[11px]">{incident.ref}</TD>
              <TD className="max-w-[220px] truncate text-xs">{incident.subject}</TD>
              <TD>
                <SeverityBadge severity={incident.severity} />
              </TD>
              <TD>
                <StatusBadge status={incident.status} />
              </TD>
              <TD className={overdue ? "text-[11px] text-destructive" : "text-[11px] text-muted-foreground"}>
                {formatRelative(incident.sla_due_at, locale)}
              </TD>
            </TR>
          );
        })}
      </TBody>
    </Table>
  );
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">{label}</p>
      <p className="mt-0.5 text-xs leading-relaxed">{value}</p>
    </div>
  );
}
