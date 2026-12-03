"use client";

import { CheckCircle2, Loader2, ShieldCheck, ShieldX, XCircle } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { MetricCard } from "@/components/metric-card";
import { PageHeader } from "@/components/page-header";
import { Badge, RiskBadge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Empty } from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { api, type Approval, type AuditItem, type PolicyRule } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { formatDateTime, formatNumber, formatRelative } from "@/lib/format";
import { useI18n } from "@/lib/i18n";

export default function GovernancePage() {
  const { t, locale } = useI18n();
  const { user } = useAuth();
  const [pending, setPending] = useState<Approval[]>([]);
  const [history, setHistory] = useState<Approval[]>([]);
  const [policies, setPolicies] = useState<PolicyRule[]>([]);
  const [audit, setAudit] = useState<AuditItem[]>([]);
  const [chain, setChain] = useState<{ valid: boolean; checked: number; reason: string | null } | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const canReadApprovals = Boolean(user?.permissions.includes("approval:read"));
  const canDecide = Boolean(user?.permissions.includes("approval:decide"));
  const canReadAudit = Boolean(user?.permissions.includes("audit:read"));

  const load = useCallback(async () => {
    const tasks: Promise<void>[] = [
      api.policies().then(setPolicies).catch(() => undefined),
    ];
    if (canReadApprovals) {
      tasks.push(
        api.approvals("pending").then(setPending).catch(() => undefined),
        api.approvals().then((rows) => setHistory(rows.filter((row) => row.status !== "pending"))).catch(() => undefined),
      );
    }
    if (canReadAudit) {
      tasks.push(api.audit(40).then((page) => setAudit(page.items)).catch(() => undefined));
    }
    await Promise.all(tasks);
  }, [canReadApprovals, canReadAudit]);

  useEffect(() => {
    void load();
  }, [load]);

  async function decide(approval: Approval, decision: "approved" | "rejected") {
    setBusy(approval.id);
    setError(null);
    try {
      await api.decide(approval.id, decision, note || undefined);
      setNote("");
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  async function verifyChain() {
    setBusy("chain");
    try {
      setChain(await api.verifyAudit());
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="space-y-4">
      <PageHeader
        title={t("governance.title")}
        subtitle={t("governance.subtitle")}
        actions={
          <Button variant="outline" size="sm" onClick={load}>
            {t("action.refresh")}
          </Button>
        }
      />

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard label={t("governance.pending")} value={formatNumber(pending.length, locale)} tone={pending.length ? "warning" : "default"} />
        <MetricCard label={t("governance.history")} value={formatNumber(history.length, locale)} />
        <MetricCard label={t("tools.rules")} value={formatNumber(policies.length, locale)} />
        <MetricCard
          label={t("governance.audit")}
          value={chain ? (chain.valid ? t("governance.chainValid") : t("governance.chainBroken")) : "—"}
          tone={chain ? (chain.valid ? "success" : "danger") : "default"}
          hint={chain ? `${chain.checked} entradas` : undefined}
          icon={
            chain ? (
              chain.valid ? <ShieldCheck className="h-4 w-4 text-success" /> : <ShieldX className="h-4 w-4 text-destructive" />
            ) : undefined
          }
        />
      </div>

      {error ? (
        <Card className="border-destructive/40">
          <CardContent className="p-3 text-xs text-destructive">{error}</CardContent>
        </Card>
      ) : null}

      <Tabs defaultValue={canReadApprovals ? "approvals" : "policies"}>
        <TabsList>
          <TabsTrigger value="approvals">{t("governance.pending")} ({pending.length})</TabsTrigger>
          <TabsTrigger value="policies">{t("governance.policies")}</TabsTrigger>
          <TabsTrigger value="audit">{t("governance.audit")}</TabsTrigger>
        </TabsList>

        <TabsContent value="approvals">
          <Card>
            <CardHeader>
              <CardTitle>{t("governance.pending")}</CardTitle>
              <CardDescription>
                Aprovações vinculadas a uma ação, um alvo e um prazo. O solicitante não pode aprovar a
                própria ação.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              {!canReadApprovals ? (
                <Empty label="Seu perfil não possui permissão approval:read." />
              ) : pending.length === 0 ? (
                <Empty label={t("common.empty")} />
              ) : (
                pending.map((approval) => (
                  <div key={approval.id} className="rounded-md border border-border p-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <p className="text-xs font-semibold">{approval.tool}</p>
                        <p className="text-[11px] text-muted-foreground">{approval.reason}</p>
                      </div>
                      <div className="flex items-center gap-1">
                        <RiskBadge risk={approval.risk} />
                        <Badge variant="neutral">
                          {t("governance.expiresAt")} {formatRelative(approval.expires_at, locale)}
                        </Badge>
                      </div>
                    </div>
                    <pre className="mt-2 max-h-24 overflow-auto rounded bg-muted p-2 text-[10px]">
                      {JSON.stringify(approval.args, null, 2)}
                    </pre>
                    <p className="mt-1.5 text-[10px] text-muted-foreground">
                      {t("governance.requestedBy")}: {approval.requested_by.slice(0, 8)} · {formatDateTime(approval.created_at, locale)}
                    </p>
                    {canDecide ? (
                      <div className="mt-2 flex flex-wrap items-center gap-2">
                        <Input
                          value={note}
                          onChange={(event) => setNote(event.target.value)}
                          placeholder={t("governance.note")}
                          className="h-8 max-w-xs text-xs"
                        />
                        <Button size="sm" variant="success" onClick={() => decide(approval, "approved")} disabled={busy === approval.id}>
                          {busy === approval.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <CheckCircle2 className="h-3.5 w-3.5" />}
                          {t("action.approve")}
                        </Button>
                        <Button size="sm" variant="destructive" onClick={() => decide(approval, "rejected")} disabled={busy === approval.id}>
                          <XCircle className="h-3.5 w-3.5" />
                          {t("action.reject")}
                        </Button>
                      </div>
                    ) : (
                      <p className="mt-2 text-[10px] text-muted-foreground">
                        Somente perfis approver/admin podem decidir.
                      </p>
                    )}
                  </div>
                ))
              )}

              {history.length > 0 ? (
                <div className="pt-2">
                  <p className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
                    {t("governance.history")}
                  </p>
                  <Table>
                    <THead>
                      <TR>
                        <TH>{t("common.tool")}</TH>
                        <TH>{t("common.risk")}</TH>
                        <TH>{t("common.status")}</TH>
                        <TH>Decidido</TH>
                      </TR>
                    </THead>
                    <TBody>
                      {history.slice(0, 10).map((approval) => (
                        <TR key={approval.id}>
                          <TD className="text-xs">{approval.tool}</TD>
                          <TD>
                            <RiskBadge risk={approval.risk} />
                          </TD>
                          <TD>
                            <StatusBadge status={approval.status} />
                          </TD>
                          <TD className="text-[11px] text-muted-foreground">
                            {formatRelative(approval.decided_at ?? approval.created_at, locale)}
                          </TD>
                        </TR>
                      ))}
                    </TBody>
                  </Table>
                </div>
              ) : null}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="policies">
          <Card>
            <CardHeader>
              <CardTitle>{t("governance.policies")}</CardTitle>
              <CardDescription>
                O LLM nunca é a autoridade de segurança: cada ação passa por estas regras determinísticas.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-2">
              {policies.map((rule) => (
                <div key={rule.id} className="rounded-md border border-border p-2.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-xs font-semibold">
                      <span className="font-mono text-muted-foreground">{rule.id}</span> {rule.title}
                    </p>
                    <Badge
                      variant={
                        rule.enforcement === "deny"
                          ? "destructive"
                          : rule.enforcement === "require_approval"
                            ? "warning"
                            : "success"
                      }
                    >
                      {rule.enforcement}
                    </Badge>
                  </div>
                  <p className="mt-1 text-[11px] text-muted-foreground">{rule.description}</p>
                </div>
              ))}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="audit">
          <Card>
            <CardHeader className="flex-row items-center justify-between">
              <div>
                <CardTitle>{t("governance.audit")}</CardTitle>
                <CardDescription>
                  Cadeia de hashes append-only; alterar uma entrada invalida todas as seguintes.
                </CardDescription>
              </div>
              <Button variant="outline" size="sm" onClick={verifyChain} disabled={busy === "chain" || !canReadAudit}>
                {busy === "chain" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ShieldCheck className="h-3.5 w-3.5" />}
                {t("governance.verifyChain")}
              </Button>
            </CardHeader>
            <CardContent>
              {!canReadAudit ? (
                <Empty label="Seu perfil não possui permissão audit:read." />
              ) : audit.length === 0 ? (
                <Empty label={t("common.empty")} />
              ) : (
                <Table>
                  <THead>
                    <TR>
                      <TH>#</TH>
                      <TH>Ação</TH>
                      <TH>Recurso</TH>
                      <TH>Decisão</TH>
                      <TH>Hash</TH>
                      <TH>Quando</TH>
                    </TR>
                  </THead>
                  <TBody>
                    {audit.map((entry) => (
                      <TR key={entry.seq}>
                        <TD className="font-mono text-[10px] text-muted-foreground">{entry.seq}</TD>
                        <TD className="text-[11px]">{entry.action}</TD>
                        <TD className="max-w-[160px] truncate text-[11px] text-muted-foreground">{entry.resource}</TD>
                        <TD>
                          <StatusBadge status={entry.decision} />
                        </TD>
                        <TD className="font-mono text-[10px] text-muted-foreground">
                          {entry.entry_hash.slice(0, 12)}…
                        </TD>
                        <TD className="text-[10px] text-muted-foreground">
                          {formatRelative(entry.created_at, locale)}
                        </TD>
                      </TR>
                    ))}
                  </TBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  );
}
