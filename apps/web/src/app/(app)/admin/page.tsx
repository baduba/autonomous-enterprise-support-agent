"use client";

import { AlertTriangle, Ban, Check, Loader2, RefreshCw, ShieldCheck, Sliders } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Empty } from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";
import { api, type AuditItem, type GovernanceSnapshot, type GovernanceUser } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { formatMoney, formatNumber, formatPercent } from "@/lib/format";
import { useI18n } from "@/lib/i18n";

const copy = {
  "pt-BR": {
    title: "Governança de IA",
    subtitle: "Orçamento, modelos e limites por usuário — aplicados no backend, não na tela.",
    noAccess: "Seu perfil não possui acesso à governança.",
    refresh: "Atualizar",
    inference: "Inferência real",
    inferenceOn: "liberada",
    inferenceOff: "bloqueada (kill switch)",
    disabledModels: "Modelos desabilitados",
    breakers: "Circuit breakers",
    none: "nenhum",
    open: "aberto",
    closed: "fechado",
    users: "Usuários do tenant",
    user: "Usuário",
    role: "Papel",
    dayLimit: "Teto dia",
    monthLimit: "Teto mês",
    consumed: "Consumido",
    stateCol: "Estado",
    blocked: "bloqueado",
    active: "ativo",
    configure: "Configurar",
    reason: "Motivo da alteração",
    save: "Salvar limites",
    saving: "Salvando",
    saved: "Limites aplicados.",
    models: "Modelos permitidos (vírgula)",
    providers: "Provedores permitidos",
    rpm: "RPM",
    tpm: "TPM",
    maxTokens: "Tokens por workflow",
    maxCalls: "Chamadas por workflow",
    maxConcurrency: "Concorrência",
    block: "Bloquear usuário",
    unblock: "Desbloquear usuário",
    modelSection: "Modelos do tenant",
    modelSectionHint: "Desabilitar aqui vale para toda inferência: o orquestrador consulta antes de cada chamada.",
    enable: "Habilitar",
    disable: "Desabilitar",
    killSwitch: "Interromper novas inferências",
    resume: "Retomar inferências",
    audit: "Auditoria de governança",
    emptyAudit: "Nenhuma alteração registrada ainda.",
    emptyUsers: "Nenhum usuário visível para este tenant.",
    zeroBudget: "Zerar orçamento (demo)",
    zeroHint: "Teto em US$ 0,000001: o próximo run é recusado pela reserva de orçamento.",
    evidenceHint:
      "Salvar aqui altera o limite efetivo lido antes de cada inferência. O bloqueio aparece em aesa_limit_blocks_total{scope=\"budget\"} e na auditoria abaixo.",
    colAction: "Ação",
    colActor: "Ator",
    colResource: "Recurso",
    colPayload: "Payload",
    source: "Fonte: GET /admin/governance · PUT /admin/governance/users/{id} · PUT /admin/governance/models · POST /admin/governance/inference",
  },
  "en-US": {
    title: "AI governance",
    subtitle: "Budget, models and limits per user — enforced in the backend, not in the UI.",
    noAccess: "Your role has no access to governance.",
    refresh: "Refresh",
    inference: "Real inference",
    inferenceOn: "allowed",
    inferenceOff: "blocked (kill switch)",
    disabledModels: "Disabled models",
    breakers: "Circuit breakers",
    none: "none",
    open: "open",
    closed: "closed",
    users: "Tenant users",
    user: "User",
    role: "Role",
    dayLimit: "Day cap",
    monthLimit: "Month cap",
    consumed: "Consumed",
    stateCol: "State",
    blocked: "blocked",
    active: "active",
    configure: "Configure",
    reason: "Change reason",
    save: "Save limits",
    saving: "Saving",
    saved: "Limits applied.",
    models: "Allowed models (comma)",
    providers: "Allowed providers",
    rpm: "RPM",
    tpm: "TPM",
    maxTokens: "Tokens per workflow",
    maxCalls: "Calls per workflow",
    maxConcurrency: "Concurrency",
    block: "Block user",
    unblock: "Unblock user",
    modelSection: "Tenant models",
    modelSectionHint: "Disabling here applies to every inference: the orchestrator checks before each call.",
    enable: "Enable",
    disable: "Disable",
    killSwitch: "Stop new inferences",
    resume: "Resume inferences",
    audit: "Governance audit",
    emptyAudit: "No changes recorded yet.",
    emptyUsers: "No users visible for this tenant.",
    zeroBudget: "Zero the budget (demo)",
    zeroHint: "Caps at US$ 0.000001: the next run is refused by the budget reservation.",
    evidenceHint:
      "Saving here changes the effective limit read before every inference. The block shows up in aesa_limit_blocks_total{scope=\"budget\"} and in the audit below.",
    colAction: "Action",
    colActor: "Actor",
    colResource: "Resource",
    colPayload: "Payload",
    source: "Source: GET /admin/governance · PUT /admin/governance/users/{id} · PUT /admin/governance/models · POST /admin/governance/inference",
  },
} as const;

type Draft = {
  user_day_usd: string;
  user_month_usd: string;
  allowed_models: string;
  allowed_providers: string;
  rpm: string;
  tpm: string;
  max_tokens: string;
  max_calls: string;
  max_concurrency: string;
  blocked: boolean;
  reason: string;
};

function toDraft(row: GovernanceUser): Draft {
  return {
    user_day_usd: String(row.day_limit_usd ?? ""),
    user_month_usd: String(row.month_limit_usd ?? ""),
    allowed_models: (row.allowed_models ?? []).join(", "),
    allowed_providers: (row.allowed_providers ?? []).join(", "),
    rpm: row.rpm == null ? "" : String(row.rpm),
    tpm: row.tpm == null ? "" : String(row.tpm),
    max_tokens: row.max_tokens == null ? "" : String(row.max_tokens),
    max_calls: row.max_calls == null ? "" : String(row.max_calls),
    max_concurrency: row.max_concurrency == null ? "" : String(row.max_concurrency),
    blocked: row.blocked,
    reason: "",
  };
}

function numberOrNull(value: string): number | null {
  const trimmed = value.trim();
  if (trimmed === "") return null;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
}

function splitList(value: string): string[] | null {
  const items = value.split(",").map((item) => item.trim()).filter(Boolean);
  return items.length ? items : null;
}

export default function AdminGovernancePage() {
  const { t, locale } = useI18n();
  const c = copy[locale];
  const { user } = useAuth();
  const [snapshot, setSnapshot] = useState<GovernanceSnapshot | null>(null);
  const [state, setState] = useState<{
    inference_enabled: boolean;
    circuit_breakers: Record<string, { open: boolean; failures: number }>;
  } | null>(null);
  const [audit, setAudit] = useState<AuditItem[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const canRead = Boolean(user?.permissions.includes("admin:governance"));

  const load = useCallback(async () => {
    if (!canRead) {
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const [snap, st, page] = await Promise.all([
        api.governance(),
        api.governanceState(),
        api.audit(30).catch(() => ({ items: [] as AuditItem[], total: 0 })),
      ]);
      setSnapshot(snap);
      setState(st);
      setAudit(page.items.filter((item) => item.action.startsWith("admin.governance")));
      setError(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoading(false);
    }
  }, [canRead]);

  useEffect(() => {
    void load();
  }, [load]);

  function select(row: GovernanceUser) {
    setSelected(row.user_id);
    setDraft(toDraft(row));
    setNotice(null);
  }

  async function save() {
    if (!selected || !draft) return;
    setBusy("save");
    setError(null);
    setNotice(null);
    try {
      await api.governanceUpdate(selected, {
        user_day_usd: numberOrNull(draft.user_day_usd),
        user_month_usd: numberOrNull(draft.user_month_usd),
        allowed_models: splitList(draft.allowed_models),
        allowed_providers: splitList(draft.allowed_providers),
        rpm: numberOrNull(draft.rpm),
        tpm: numberOrNull(draft.tpm),
        max_tokens: numberOrNull(draft.max_tokens),
        max_calls: numberOrNull(draft.max_calls),
        max_concurrency: numberOrNull(draft.max_concurrency),
        blocked: draft.blocked,
        reason: draft.reason,
      });
      setNotice(c.saved);
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  async function zeroBudget() {
    if (!selected) return;
    setBusy("zero");
    try {
      await api.governanceUpdate(selected, {
        user_day_usd: 0.000001,
        user_month_usd: 0.000001,
        reason: "demonstração de bloqueio por orçamento",
      });
      setNotice(c.saved);
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  async function toggleModel(model: string, disabled: boolean) {
    setBusy(model);
    try {
      const result = await api.governanceToggleModel(model, disabled);
      setSnapshot((current) =>
        current ? { ...current, disabled_models: result.disabled_models } : current,
      );
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  async function toggleInference() {
    if (!state) return;
    setBusy("inference");
    try {
      await api.governanceInference(!state.inference_enabled);
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  if (!canRead) {
    return (
      <div className="space-y-4">
        <PageHeader title={c.title} subtitle={c.subtitle} />
        <Card>
          <CardContent className="py-8 text-sm text-muted-foreground">{c.noAccess}</CardContent>
        </Card>
      </div>
    );
  }

  const models = Array.from(new Set(snapshot?.users.flatMap((row) => row.allowed_models) ?? []));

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
          <CardContent className="flex items-center gap-2 py-3 text-xs text-destructive">
            <AlertTriangle className="h-4 w-4" /> {error}
          </CardContent>
        </Card>
      ) : null}
      {notice ? (
        <Card className="border-success/40">
          <CardContent className="flex items-center gap-2 py-3 text-xs text-success">
            <Check className="h-4 w-4" /> {notice}
          </CardContent>
        </Card>
      ) : null}

      <div className="grid gap-3 md:grid-cols-3">
        <Card>
          <CardHeader className="pb-2">
            <CardDescription>{c.inference}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2">
            <Badge variant={state?.inference_enabled ? "success" : "warning"}>
              {state?.inference_enabled ? c.inferenceOn : c.inferenceOff}
            </Badge>
            <Button variant="outline" className="w-full" onClick={() => void toggleInference()} disabled={busy === "inference"}>
              {state?.inference_enabled ? <Ban className="h-4 w-4" /> : <ShieldCheck className="h-4 w-4" />}
              {state?.inference_enabled ? c.killSwitch : c.resume}
            </Button>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardDescription>{c.disabledModels}</CardDescription>
          </CardHeader>
          <CardContent className="text-xs">
            {snapshot?.disabled_models.length ? (
              <div className="flex flex-wrap gap-1">
                {snapshot.disabled_models.map((model) => (
                  <Badge key={model} variant="warning">
                    {model}
                  </Badge>
                ))}
              </div>
            ) : (
              <span className="text-muted-foreground">{c.none}</span>
            )}
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardDescription>{c.breakers}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-1 text-xs">
            {state && Object.keys(state.circuit_breakers).length ? (
              Object.entries(state.circuit_breakers).map(([key, value]) => (
                <div key={key} className="flex items-center justify-between gap-2">
                  <span className="truncate font-mono text-[11px]">{key}</span>
                  <Badge variant={value.open ? "warning" : "success"}>{value.open ? c.open : c.closed}</Badge>
                </div>
              ))
            ) : (
              <span className="text-muted-foreground">{c.none}</span>
            )}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm">{c.users}</CardTitle>
          <CardDescription>{c.source}</CardDescription>
        </CardHeader>
        <CardContent>
          {snapshot?.users.length ? (
            <Table>
              <THead>
                <TR>
                  <TH>{c.user}</TH>
                  <TH>{c.role}</TH>
                  <TH>{c.dayLimit}</TH>
                  <TH>{c.monthLimit}</TH>
                  <TH>{c.consumed}</TH>
                  <TH>{c.stateCol}</TH>
                  <TH> </TH>
                </TR>
              </THead>
              <TBody>
                {snapshot.users.map((row) => (
                  <TR key={row.user_id} className={selected === row.user_id ? "bg-accent/40" : undefined}>
                    <TD className="text-xs">{row.email}</TD>
                    <TD className="text-xs">{row.role}</TD>
                    <TD className="text-xs">{formatMoney(row.day_limit_usd, locale)}</TD>
                    <TD className="text-xs">{formatMoney(row.month_limit_usd, locale)}</TD>
                    <TD className="text-xs">
                      {formatMoney(row.spent_usd, locale)}
                      {row.reserved_usd > 0 ? ` (+${formatMoney(row.reserved_usd, locale)})` : ""}
                      <span className="ml-1 text-muted-foreground">{formatPercent(row.ratio, locale)}</span>
                    </TD>
                    <TD>
                      <Badge variant={row.blocked ? "warning" : "success"}>
                        {row.blocked ? c.blocked : c.active}
                      </Badge>
                    </TD>
                    <TD>
                      <Button variant="outline" onClick={() => select(row)}>
                        <Sliders className="h-3.5 w-3.5" /> {c.configure}
                      </Button>
                    </TD>
                  </TR>
                ))}
              </TBody>
            </Table>
          ) : (
            <Empty label={c.emptyUsers} />
          )}
        </CardContent>
      </Card>

      {draft && selected ? (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">
              {snapshot?.users.find((row) => row.user_id === selected)?.email}
            </CardTitle>
            <CardDescription>{c.evidenceHint}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="grid gap-3 md:grid-cols-3">
              <label className="space-y-1 text-xs">
                <span className="font-medium">{c.dayLimit} (US$)</span>
                <Input value={draft.user_day_usd} onChange={(event) => setDraft({ ...draft, user_day_usd: event.target.value })} />
              </label>
              <label className="space-y-1 text-xs">
                <span className="font-medium">{c.monthLimit} (US$)</span>
                <Input value={draft.user_month_usd} onChange={(event) => setDraft({ ...draft, user_month_usd: event.target.value })} />
              </label>
              <label className="space-y-1 text-xs">
                <span className="font-medium">{c.maxConcurrency}</span>
                <Input value={draft.max_concurrency} onChange={(event) => setDraft({ ...draft, max_concurrency: event.target.value })} />
              </label>
              <label className="space-y-1 text-xs md:col-span-2">
                <span className="font-medium">{c.models}</span>
                <Input value={draft.allowed_models} onChange={(event) => setDraft({ ...draft, allowed_models: event.target.value })} />
              </label>
              <label className="space-y-1 text-xs">
                <span className="font-medium">{c.providers}</span>
                <Input value={draft.allowed_providers} onChange={(event) => setDraft({ ...draft, allowed_providers: event.target.value })} />
              </label>
              <label className="space-y-1 text-xs">
                <span className="font-medium">{c.rpm}</span>
                <Input value={draft.rpm} onChange={(event) => setDraft({ ...draft, rpm: event.target.value })} />
              </label>
              <label className="space-y-1 text-xs">
                <span className="font-medium">{c.tpm}</span>
                <Input value={draft.tpm} onChange={(event) => setDraft({ ...draft, tpm: event.target.value })} />
              </label>
              <label className="space-y-1 text-xs">
                <span className="font-medium">{c.maxTokens}</span>
                <Input value={draft.max_tokens} onChange={(event) => setDraft({ ...draft, max_tokens: event.target.value })} />
              </label>
              <label className="space-y-1 text-xs">
                <span className="font-medium">{c.maxCalls}</span>
                <Input value={draft.max_calls} onChange={(event) => setDraft({ ...draft, max_calls: event.target.value })} />
              </label>
              <label className="space-y-1 text-xs md:col-span-2">
                <span className="font-medium">{c.reason}</span>
                <Input value={draft.reason} onChange={(event) => setDraft({ ...draft, reason: event.target.value })} />
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button onClick={() => void save()} disabled={busy === "save"}>
                {busy === "save" ? <Loader2 className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" />}
                {busy === "save" ? c.saving : c.save}
              </Button>
              <Button variant="outline" onClick={() => setDraft({ ...draft, blocked: !draft.blocked })}>
                <Ban className="h-4 w-4" /> {draft.blocked ? c.unblock : c.block}
              </Button>
              <Button variant="outline" onClick={() => void zeroBudget()} disabled={busy === "zero"}>
                {busy === "zero" ? <Loader2 className="h-4 w-4 animate-spin" /> : <AlertTriangle className="h-4 w-4" />}
                {c.zeroBudget}
              </Button>
              <span className="text-[11px] text-muted-foreground">{c.zeroHint}</span>
            </div>
          </CardContent>
        </Card>
      ) : null}

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm">{c.modelSection}</CardTitle>
          <CardDescription>{c.modelSectionHint}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-2">
          {models.length ? (
            models.map((model) => {
              const disabled = snapshot?.disabled_models.includes(model) ?? false;
              return (
                <div key={model} className="flex items-center justify-between gap-2 rounded-md border border-border px-3 py-2">
                  <span className="font-mono text-xs">{model}</span>
                  <Button variant="outline" onClick={() => void toggleModel(model, !disabled)} disabled={busy === model}>
                    {busy === model ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Ban className="h-3.5 w-3.5" />}
                    {disabled ? c.enable : c.disable}
                  </Button>
                </div>
              );
            })
          ) : (
            <Empty label={c.none} />
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm">{c.audit}</CardTitle>
        </CardHeader>
        <CardContent>
          {audit.length ? (
            <Table>
              <THead>
                <TR>
                  <TH>#</TH>
                  <TH>{c.colAction}</TH>
                  <TH>{c.colActor}</TH>
                  <TH>{c.colResource}</TH>
                  <TH>{c.colPayload}</TH>
                </TR>
              </THead>
              <TBody>
                {audit.map((item) => (
                  <TR key={`${item.seq}-${item.action}`}>
                    <TD className="text-xs">{formatNumber(item.seq, locale)}</TD>
                    <TD className="text-xs">{item.action}</TD>
                    <TD className="text-xs">{item.actor_id ?? "-"}</TD>
                    <TD className="max-w-[220px] truncate text-xs">{item.resource}</TD>
                    <TD className="max-w-[320px] truncate font-mono text-[11px] text-muted-foreground">
                      {JSON.stringify(item.payload)}
                    </TD>
                  </TR>
                ))}
              </TBody>
            </Table>
          ) : (
            <Empty label={c.emptyAudit} />
          )}
        </CardContent>
      </Card>
    </div>
  );
}
