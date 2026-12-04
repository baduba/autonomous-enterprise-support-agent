"use client";

import {
  Activity,
  Bot,
  FlaskConical,
  Gauge,
  Presentation,
  LayoutDashboard,
  Loader2,
  LogOut,
  RefreshCw,
  ShieldCheck,
  Siren,
  SlidersHorizontal,
  TrendingUp,
  Wrench,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { LocaleToggle } from "@/components/locale-toggle";
import { ThemeToggle } from "@/components/theme-toggle";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";

const NAV = [
  { href: "/demo", key: "nav.demo", icon: Presentation },
  { href: "/ops", key: "nav.ops", icon: LayoutDashboard },
  { href: "/agent", key: "nav.agent", icon: Bot },
  { href: "/incidents", key: "nav.incidents", icon: Siren },
  { href: "/governance", key: "nav.governance", icon: ShieldCheck },
  { href: "/admin", key: "nav.admin", icon: SlidersHorizontal },
  { href: "/impact", key: "nav.impact", icon: TrendingUp },
  { href: "/failure-lab", key: "nav.failureLab", icon: FlaskConical },
  { href: "/observability", key: "nav.observability", icon: Activity },
  { href: "/tools", key: "nav.tools", icon: Wrench },
] as const;

export default function AppLayout({ children }: { children: React.ReactNode }) {
  const { user, loading, logout } = useAuth();
  const { t, locale } = useI18n();
  const pathname = usePathname();
  const router = useRouter();
  const [config, setConfig] = useState<{ llm_mode: string; llm_simulated: boolean } | null>(null);
  const [resetting, setResetting] = useState(false);

  useEffect(() => {
    if (!loading && !user) router.replace("/login");
  }, [loading, user, router]);

  useEffect(() => {
    api.config().then(setConfig).catch(() => setConfig(null));
  }, []);

  async function resetDemo() {
    setResetting(true);
    try {
      await api.resetDemo();
    } finally {
      setResetting(false);
    }
  }

  if (loading || !user) {
    return (
      <main className="flex min-h-screen items-center justify-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" />
        {t("common.loading")}
      </main>
    );
  }

  return (
    <div className="flex min-h-screen">
      <aside className="hidden w-60 shrink-0 flex-col border-r border-border bg-card/60 md:flex">
        <div className="flex items-center gap-2 border-b border-border px-4 py-4">
          <Gauge className="h-5 w-5 text-primary" />
          <div>
            <p className="text-sm font-semibold leading-none tracking-tight">{t("app.name")}</p>
            <p className="mt-1 text-[10px] uppercase tracking-wide text-muted-foreground">
              {t("app.tagline")}
            </p>
          </div>
        </div>

        <nav className="flex-1 space-y-1 p-2" aria-label="main">
          {NAV.map((item) => {
            const active = pathname === item.href;
            const Icon = item.icon;
            return (
              <Link
                key={item.href}
                href={item.href}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "flex items-center gap-2 rounded-md px-2.5 py-2 text-xs font-medium transition-colors",
                  active
                    ? "bg-primary/10 text-primary"
                    : "text-muted-foreground hover:bg-accent hover:text-foreground",
                )}
              >
                <Icon className="h-4 w-4" />
                {t(item.key)}
              </Link>
            );
          })}
        </nav>

        <div className="space-y-2 border-t border-border p-3">
          <div className="rounded-md bg-muted/60 p-2.5">
            <p className="truncate text-xs font-medium">{user.full_name}</p>
            <p className="truncate text-[10px] text-muted-foreground">{user.email}</p>
            <div className="mt-1.5 flex flex-wrap gap-1">
              <Badge variant="outline">{user.role}</Badge>
              <Badge variant="neutral">{user.tenant_id.replace("tenant-", "")}</Badge>
            </div>
          </div>
          <div className="flex gap-2">
            <LocaleToggle />
            <ThemeToggle label={t("theme.toggle")} />
          </div>
          {user.permissions.includes("admin:reset") ? (
            <Button variant="outline" size="sm" className="w-full" onClick={resetDemo} disabled={resetting}>
              <RefreshCw className={cn("h-3.5 w-3.5", resetting && "animate-spin")} />
              {t("action.reset")}
            </Button>
          ) : null}
          <Button variant="ghost" size="sm" className="w-full justify-start" onClick={logout}>
            <LogOut className="h-3.5 w-3.5" />
            {t("action.logout")}
          </Button>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-between gap-3 border-b border-border px-4 py-3 md:px-6">
          <div className="flex items-center gap-2 md:hidden">
            <Gauge className="h-4 w-4 text-primary" />
            <span className="text-sm font-semibold">{t("app.name")}</span>
          </div>
          <p className="hidden text-xs text-muted-foreground md:block">
            {NAV.find((item) => item.href === pathname)?.key
              ? t(NAV.find((item) => item.href === pathname)!.key)
              : ""}
          </p>
          <div className="flex items-center gap-2">
            {config ? (
              <Badge
                variant={config.llm_simulated ? "warning" : "success"}
                title={t("observability.mode")}
              >
                {config.llm_simulated ? t("common.simulatedLlm") : t("common.realLlm")} · {config.llm_mode}
              </Badge>
            ) : null}
            <span className="hidden text-[10px] text-muted-foreground sm:inline">
              {locale}
            </span>
          </div>
        </header>
        <nav className="flex gap-1 overflow-x-auto border-b border-border px-2 py-2 md:hidden">
          {NAV.map((item) => {
            const active = pathname === item.href;
            const Icon = item.icon;
            return (
              <Link
                key={item.href}
                href={item.href}
                className={cn(
                  "flex shrink-0 items-center gap-1 rounded-md px-2 py-1.5 text-[11px] font-medium",
                  active ? "bg-primary/10 text-primary" : "text-muted-foreground",
                )}
              >
                <Icon className="h-3.5 w-3.5" />
                {t(item.key)}
              </Link>
            );
          })}
        </nav>
        <main className="flex-1 px-4 py-5 md:px-6">{children}</main>
      </div>
    </div>
  );
}
