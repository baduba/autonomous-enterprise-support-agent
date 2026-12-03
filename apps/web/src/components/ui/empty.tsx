import { cn } from "@/lib/utils";

export function Empty({ label, className }: { label: string; className?: string }) {
  return (
    <div
      className={cn(
        "flex items-center justify-center rounded-md border border-dashed border-border px-4 py-8 text-xs text-muted-foreground",
        className,
      )}
    >
      {label}
    </div>
  );
}
