"use client";

import { KeyRound, Loader2, Lock, ShieldCheck } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { LocaleToggle } from "@/components/locale-toggle";
import { ThemeToggle } from "@/components/theme-toggle";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/lib/i18n";

function GateForm() {
  const { t } = useI18n();
  const router = useRouter();
  const params = useSearchParams();
  const [user, setUser] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const response = await fetch("/api/portal", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user, password }),
      });
      if (!response.ok) {
        setError(t("gate.error"));
        return;
      }
      const next = params.get("next");
      // Precisa ser caminho interno: "//evil.com" também começa com "/" e viraria
      // um redirecionamento aberto depois do portão.
      const isInternal = Boolean(next) && next!.startsWith("/") && !next!.startsWith("//");
      const target = isInternal ? (next as string) : "/login";
      router.replace(target);
      router.refresh();
    } catch {
      setError(t("gate.error"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={onSubmit} className="space-y-3">
      <div className="space-y-1.5">
        <label htmlFor="gate-user" className="text-xs font-medium">
          {t("gate.user")}
        </label>
        <Input
          id="gate-user"
          autoComplete="username"
          value={user}
          onChange={(event) => setUser(event.target.value)}
          required
          autoFocus
        />
      </div>
      <div className="space-y-1.5">
        <label htmlFor="gate-password" className="text-xs font-medium">
          {t("gate.password")}
        </label>
        <Input
          id="gate-password"
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          required
        />
      </div>
      {error ? <p className="text-xs text-destructive">{error}</p> : null}
      <Button type="submit" className="w-full" disabled={busy}>
        {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <KeyRound className="h-4 w-4" />}
        {t("gate.submit")}
      </Button>
    </form>
  );
}

export default function GatePage() {
  const { t } = useI18n();

  return (
    <main className="relative flex min-h-screen items-center justify-center px-4 py-10">
      <div className="absolute right-4 top-4 flex items-center gap-2">
        <LocaleToggle />
        <ThemeToggle label={t("theme.toggle")} />
      </div>

      <div className="grid w-full max-w-3xl gap-6 lg:grid-cols-[1fr_1fr]">
        <div className="hidden flex-col justify-between rounded-lg border border-border bg-card p-6 lg:flex">
          <div>
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-5 w-5 text-primary" />
              <span className="text-sm font-semibold tracking-tight">{t("app.name")}</span>
            </div>
            <h1 className="mt-6 flex items-center gap-2 text-2xl font-semibold leading-tight tracking-tight">
              <Lock className="h-5 w-5 text-primary" />
              {t("gate.title")}
            </h1>
            <p className="mt-3 text-sm leading-relaxed text-muted-foreground">
              {t("gate.subtitle")}
            </p>
          </div>
          <ul className="mt-8 space-y-2 text-xs text-muted-foreground">
            <li>• {t("gate.bullet1")}</li>
            <li>• {t("gate.bullet2")}</li>
            <li>• {t("gate.bullet3")}</li>
          </ul>
        </div>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">{t("gate.cardTitle")}</CardTitle>
            <CardDescription>{t("gate.cardSubtitle")}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <Suspense fallback={null}>
              <GateForm />
            </Suspense>
            <p className="border-t border-border pt-3 text-[11px] leading-relaxed text-muted-foreground">
              {t("gate.afterGate")}
            </p>
          </CardContent>
        </Card>
      </div>
    </main>
  );
}
