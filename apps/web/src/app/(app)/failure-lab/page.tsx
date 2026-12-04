"use client";

import { AlertTriangle, Check, FlaskConical, Loader2, Play, RefreshCw, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { PageHeader } from "@/components/page-header";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Empty } from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import { api, type FaultState } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useI18n } from "@/lib/i18n";

const copy = {
  "pt-BR": {
    title: "Failure Lab",
    subtitle:
      "Falhas controladas, isoladas por tenant. Cada experimento mostra o que falhou, quem detectou, o mecanismo acionado e o resultado.",
    noAccess: "Apenas administradores podem operar o laboratório.",
    disabled: "O laboratório está desligado neste ambiente (AESA_DEMO_FAULTS). Nada foi alterado.",
    active: "Falha ativa",
    none: "Nenhuma falha ativa",
    clear: "Limpar falha",
    run: "Executar experimento",
    running: "Executando",
    scenario: "Cenário",
    detected: "Detectado por",
    recovered: "Mecanismo",
    result: "Resultado esperado",
    events: "Fluxo observado no run",
    steps: "Nenhum nó executado ainda.",
    hint: "O experimento cria uma sessão nova, aplica a falha ao seu tenant e dispara um chamado real.",
    outcome: "Desfecho",
    duration: "Duração",
    prompt: "Mensagem do chamado",
    degradation: "eventos de degradação",
    source: "Fonte: POST /admin/failures · GET /admin/failures · GET /runs/{id}",
  },
  "en-US": {
    title: "Failure Lab",
    subtitle:
      "Controlled failures, isolated per tenant. Each experiment shows what failed, who detected it, the mechanism triggered and the outcome.",
    noAccess: "Only administrators can operate the lab.",
    disabled: "The lab is disabled in this environment (AESA_DEMO_FAULTS). Nothing was changed.",
    active: "Active fault",
    none: "No active fault",
    clear: "Clear fault",
    run: "Run experiment",
    running: "Running",
    scenario: "Scenario",
    detected: "Detected by",
    recovered: "Mechanism",
    result: "Expected result",
    events: "Observed run flow",
    steps: "No node executed yet.",
    hint: "The experiment creates a new session, applies the fault to your tenant and fires a real ticket.",
    outcome: "Outcome",
    duration: "Duration",
    prompt: "Ticket message",
    degradation: "degradation events",
    source: "Source: POST /admin/failures · GET /admin/failures · GET /runs/{id}",
  },
} as const;

/** Texto fixo do laboratório: o que cada falha aciona. Não é métrica. */
const SCENARIOS: Record<string, { detected: string; mechanism: string; expect: string }> = {
  timeout: {
    detected: "gateway do provider (timeout)",
    mechanism: "retry com backoff → fallback para simulado",
    expect: "run conclui degradado, não trava",
  },
  rate_limit: {
    detected: "gateway do provider (HTTP 429)",
    mechanism: "retry com Retry-After → circuit breaker → fallback",
    expect: "run conclui degradado após o breaker abrir",
  },
  unavailable: {
    detected: "gateway do provider (HTTP 503)",
    mechanism: "circuit breaker → fallback simulado",
    expect: "run conclui com provider simulado e evento degraded",
  },
  slow: {
    detected: "medidor de latência do estágio",
    mechanism: "nenhum: latência alta é observada, não mascarada",
    expect: "run conclui com latência visivelmente maior",
  },
  invalid: {
    detected: "parser estrito da resposta do provider",
    mechanism: "ProviderError → fallback simulado",
    expect: "nenhuma decisão inválida autoriza mutação",
  },
  tool_failure: {
    detected: "executor de ferramentas / sandbox",
    mechanism: "idempotência + retry controlado + DLQ se esgotar",
    expect: "sem mutação duplicada",
  },
  budget_block: {
    detected: "reserva de orçamento (ledger)",
    mechanism: "degradação controlada para simulado",
    expect: "nenhuma inferência real é cobrada",
  },
  queue_saturated: {
    detected: "backpressure da API",
    mechanism: "503 com Retry-After",
    expect: "erro claro no cliente; fila não cresce",
  },
};

const DEFAULT_PROMPT = "Minha VPN caiu e não consigo acessar o ERP.";

type Outcome = {
  runId: string;
  status: string;
  steps: { node: string; status: string; summary: string }[];
  degradedEvents: number;
  elapsedMs: number;
};

export default function FailureLabPage() {
  const { locale } = useI18n();
  const c = copy[locale];
  const { user } = useAuth();
  const [modes, setModes] = useState<{ mode: string; description: string }[]>([]);
  const [current, setCurrent] = useState<FaultState | null>(null);
  const [enabled, setEnabled] = useState(true);
  const [prompt, setPrompt] = useState(DEFAULT_PROMPT);
  const [busy, setBusy] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const canUse = Boolean(user?.permissions.includes("admin:failures"));

  const load = useCallback(async () => {
    if (!canUse) return;
    try {
      const payload = await api.failures();
      setModes(payload.modes);
      setCurrent(payload.current);
      setError(null);
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : String(cause);
      if (message.toLowerCase().includes("failure_lab_disabled")) setEnabled(false);
      else setError(message);
    }
  }, [canUse]);

  useEffect(() => {
    void load();
  }, [load]);

  async function activate(mode: string, delayMs = 0) {
    setBusy(mode);
    setError(null);
    setNotice(null);
    setOutcome(null);
    try {
      const result = await api.failureActivate(mode, delayMs, 300);
      setCurrent(result.current);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  async function clear() {
    setBusy("clear");
    try {
      const result = await api.failureClear();
      setCurrent(result.current);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  async function experiment() {
    setBusy("run");
    setError(null);
    setOutcome(null);
    const started = performance.now();
    try {
      const session = await api.createSession("failure-lab");
      const accepted = await api.sendMessage(session.id, prompt);
      let detail = await api.run(accepted.run_id);
      const deadline = Date.now() + 90_000;
      while (Date.now() < deadline) {
        if (["completed", "escalated", "failed", "blocked"].includes(detail.run.status)) break;
        await new Promise((resolve) => setTimeout(resolve, 1200));
        detail = await api.run(accepted.run_id);
      }
      // Degradação observada vem das notas do estado do run: é o mesmo registro
      // que o orquestrador grava quando cai para o provider simulado.
      const notes = JSON.stringify(detail.run.state ?? {}).toLowerCase();
      const degraded = ["degraded", "fallback", "circuit", "simulated"].filter((needle) =>
        notes.includes(needle),
      ).length;
      setOutcome({
        runId: accepted.run_id,
        status: detail.run.status,
        steps: detail.steps.map((step) => ({
          node: step.node,
          status: step.status,
          summary: step.summary,
        })),
        degradedEvents: degraded,
        elapsedMs: Math.round(performance.now() - started),
      });
      setNotice(`run ${accepted.run_id.slice(0, 8)} · ${detail.run.status}`);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy(null);
    }
  }

  if (!canUse) {
    return (
      <div className="space-y-4">
        <PageHeader title={c.title} subtitle={c.subtitle} />
        <Card>
          <CardContent className="py-8 text-sm text-muted-foreground">{c.noAccess}</CardContent>
        </Card>
      </div>
    );
  }

  if (!enabled) {
    return (
      <div className="space-y-4">
        <PageHeader title={c.title} subtitle={c.subtitle} />
        <Card className="border-warning/40">
          <CardContent className="flex items-center gap-2 py-4 text-xs text-warning">
            <AlertTriangle className="h-4 w-4" /> {c.disabled}
          </CardContent>
        </Card>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <PageHeader
        title={c.title}
        subtitle={c.subtitle}
        actions={
          <>
            <Button variant="outline" onClick={() => void load()}>
              <RefreshCw className="h-4 w-4" /> {c.active}
            </Button>
            <Button variant="outline" onClick={() => void clear()} disabled={busy === "clear"}>
              <X className="h-4 w-4" /> {c.clear}
            </Button>
          </>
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

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="flex items-center gap-2 text-sm">
            <FlaskConical className="h-4 w-4" /> {c.scenario}
          </CardTitle>
          <CardDescription>{c.hint}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex items-center gap-2 text-xs">
            <span className="text-muted-foreground">{c.active}:</span>
            {current?.active ? (
              <Badge variant="warning">{current.mode}</Badge>
            ) : (
              <Badge variant="success">{c.none}</Badge>
            )}
          </div>
          <div className="grid gap-2 md:grid-cols-2">
            {modes.map((mode) => {
              const meta = SCENARIOS[mode.mode];
              return (
                <div key={mode.mode} className="rounded-md border border-border p-3">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="text-xs font-medium">{mode.mode}</p>
                      <p className="text-[11px] text-muted-foreground">{mode.description}</p>
                    </div>
                    <Button
                      variant="outline"
                      onClick={() => void activate(mode.mode, mode.mode === "slow" ? 1500 : 0)}
                      disabled={busy === mode.mode}
                    >
                      {busy === mode.mode ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Play className="h-3.5 w-3.5" />
                      )}
                    </Button>
                  </div>
                  {meta ? (
                    <dl className="mt-2 space-y-0.5 text-[11px] text-muted-foreground">
                      <div>
                        <dt className="inline font-medium">{c.detected}: </dt>
                        <dd className="inline">{meta.detected}</dd>
                      </div>
                      <div>
                        <dt className="inline font-medium">{c.recovered}: </dt>
                        <dd className="inline">{meta.mechanism}</dd>
                      </div>
                      <div>
                        <dt className="inline font-medium">{c.result}: </dt>
                        <dd className="inline">{meta.expect}</dd>
                      </div>
                    </dl>
                  ) : null}
                </div>
              );
            })}
          </div>
          <div className="flex flex-wrap items-end gap-2 border-t border-border pt-3">
            <label className="min-w-[280px] flex-1 space-y-1 text-xs">
              <span className="font-medium">{c.prompt}</span>
              <Input value={prompt} onChange={(event) => setPrompt(event.target.value)} />
            </label>
            <Button onClick={() => void experiment()} disabled={busy === "run" || !current?.active}>
              {busy === "run" ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Play className="h-4 w-4" />
              )}
              {busy === "run" ? c.running : c.run}
            </Button>
          </div>
          <p className="text-[11px] text-muted-foreground">{c.source}</p>
        </CardContent>
      </Card>

      {outcome ? (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">{c.events}</CardTitle>
            <CardDescription>
              {c.outcome}: <strong>{outcome.status}</strong> · {c.duration}{" "}
              {(outcome.elapsedMs / 1000).toFixed(1)}s · {outcome.degradedEvents}{" "}
              {c.degradation}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {outcome.steps.length ? (
              <ol className="space-y-1">
                {outcome.steps.map((step) => (
                  <li key={step.node} className="flex items-start gap-2 text-[11px]">
                    <Badge
                      variant={
                        step.status === "ok"
                          ? "success"
                          : step.status === "error"
                            ? "destructive"
                            : "neutral"
                      }
                    >
                      {step.status}
                    </Badge>
                    <span className="font-medium">{step.node}</span>
                    <span className="truncate text-muted-foreground">{step.summary}</span>
                  </li>
                ))}
              </ol>
            ) : (
              <Empty label={c.steps} />
            )}
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
