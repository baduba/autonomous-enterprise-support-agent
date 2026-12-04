"use client";

import { Loader2, LogIn, ShieldCheck } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { LocaleToggle } from "@/components/locale-toggle";
import { ThemeToggle } from "@/components/theme-toggle";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { getToken } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useI18n } from "@/lib/i18n";

export default function LoginPage() {
  const { t } = useI18n();
  const { login, user } = useAuth();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (getToken() || user) router.replace("/ops");
  }, [router, user]);

  async function onSubmit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email.trim(), password);
    } catch {
      setError(t("login.error"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="relative flex min-h-screen items-center justify-center px-4 py-10">
      <div className="absolute right-4 top-4 flex items-center gap-2">
        <LocaleToggle />
        <ThemeToggle label={t("theme.toggle")} />
      </div>

      <div className="grid w-full max-w-4xl gap-6 lg:grid-cols-[1fr_1.05fr]">
        <div className="hidden flex-col justify-between rounded-lg border border-border bg-card p-6 lg:flex">
          <div>
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-5 w-5 text-primary" />
              <span className="text-sm font-semibold tracking-tight">{t("app.name")}</span>
            </div>
            <h1 className="mt-6 text-2xl font-semibold leading-tight tracking-tight">
              {t("app.tagline")}
            </h1>
            <p className="mt-3 text-sm leading-relaxed text-muted-foreground">
              Portuguese / English · T0 · T1 · T2 · determinist policy engine · human approval ·
              tamper-evident audit.
            </p>
          </div>
          <ul className="mt-8 space-y-2 text-xs text-muted-foreground">
            <li>• Every write action is validated by a deterministic policy engine.</li>
            <li>• High-risk actions require a human approval bound to the action.</li>
            <li>• 100% synthetic data. No real corporate system is touched.</li>
          </ul>
        </div>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">{t("login.title")}</CardTitle>
            <CardDescription>{t("login.subtitle")}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <form onSubmit={onSubmit} className="space-y-3">
              <div className="space-y-1.5">
                <label htmlFor="email" className="text-xs font-medium">
                  {t("login.email")}
                </label>
                <Input
                  id="email"
                  type="email"
                  autoComplete="username"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  required
                />
              </div>
              <div className="space-y-1.5">
                <label htmlFor="password" className="text-xs font-medium">
                  {t("login.password")}
                </label>
                <Input
                  id="password"
                  type="password"
                  autoComplete="current-password"
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  required
                />
              </div>
              {error ? <p className="text-xs text-destructive">{error}</p> : null}
              <Button type="submit" className="w-full" disabled={busy}>
                {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <LogIn className="h-4 w-4" />}
                {t("login.submit")}
              </Button>
            </form>

          </CardContent>
        </Card>
      </div>
    </main>
  );
}
