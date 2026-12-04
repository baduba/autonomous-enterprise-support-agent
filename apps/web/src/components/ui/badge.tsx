import { cva, type VariantProps } from "class-variance-authority";
import * as React from "react";

import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium leading-5",
  {
    variants: {
      variant: {
        default: "border-transparent bg-primary/10 text-primary",
        secondary: "border-transparent bg-secondary text-secondary-foreground",
        outline: "border-border text-foreground",
        success: "border-transparent bg-success/15 text-success",
        warning: "border-transparent bg-warning/15 text-warning",
        destructive: "border-transparent bg-destructive/15 text-destructive",
        neutral: "border-transparent bg-muted text-muted-foreground",
      },
    },
    defaultVariants: { variant: "default" },
  },
);

export function Badge({
  className,
  variant,
  ...props
}: React.HTMLAttributes<HTMLSpanElement> & VariantProps<typeof badgeVariants>) {
  return <span className={cn(badgeVariants({ variant }), className)} {...props} />;
}

export function RiskBadge({ risk }: { risk: string }) {
  const variant =
    risk === "forbidden"
      ? "destructive"
      : risk === "high"
        ? "warning"
        : risk === "low"
          ? "default"
          : "neutral";
  return <Badge variant={variant}>{risk}</Badge>;
}

export function StatusBadge({ status }: { status: string }) {
  const map: Record<string, "success" | "warning" | "destructive" | "neutral" | "default"> = {
    completed: "success",
    active: "success",
    healthy: "success",
    resolved: "success",
    ok: "success",
    allowed_for_caller: "success",
    running: "default",
    in_progress: "default",
    awaiting_approval: "warning",
    awaiting_user: "warning",
    awaiting_human: "warning",
    pending: "warning",
    degraded: "warning",
    open: "warning",
    escalated: "destructive",
    failed: "destructive",
    blocked: "destructive",
    denied: "destructive",
    error: "destructive",
    locked: "destructive",
    closed: "neutral",
  };
  return <Badge variant={map[status] ?? "neutral"}>{status.replaceAll("_", " ")}</Badge>;
}

export function SeverityBadge({ severity }: { severity: string }) {
  const variant =
    severity === "P1" ? "destructive" : severity === "P2" ? "warning" : severity === "P3" ? "default" : "neutral";
  return <Badge variant={variant}>{severity}</Badge>;
}
