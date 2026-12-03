"use client";

import { useMemo } from "react";

export interface SeriesPoint {
  label: string;
  value: number;
  secondary?: number;
}

export function LineChart({
  data,
  height = 120,
  label,
  secondaryLabel,
}: {
  data: SeriesPoint[];
  height?: number;
  label: string;
  secondaryLabel?: string;
}) {
  const width = 480;
  const padding = { top: 8, right: 8, bottom: 18, left: 8 };

  const { primaryPath, secondaryPath, maxY, ticks } = useMemo(() => {
    const values = data.map((point) => point.value);
    const secondaryValues = data.map((point) => point.secondary ?? 0);
    const max = Math.max(1, ...values, ...secondaryValues);
    const innerWidth = width - padding.left - padding.right;
    const innerHeight = height - padding.top - padding.bottom;
    const stepX = data.length > 1 ? innerWidth / (data.length - 1) : 0;

    const toPath = (extractor: (point: SeriesPoint) => number) =>
      data
        .map((point, index) => {
          const x = padding.left + index * stepX;
          const y = padding.top + innerHeight - (extractor(point) / max) * innerHeight;
          return `${index === 0 ? "M" : "L"}${x.toFixed(2)},${y.toFixed(2)}`;
        })
        .join(" ");

    return {
      primaryPath: toPath((point) => point.value),
      secondaryPath: data.some((point) => point.secondary !== undefined)
        ? toPath((point) => point.secondary ?? 0)
        : null,
      maxY: max,
      ticks: [0, Math.round(max / 2), max],
    };
  }, [data, height]);

  if (data.length === 0) {
    return <div className="flex h-[120px] items-center justify-center text-xs text-muted-foreground">—</div>;
  }

  return (
    <figure className="w-full">
      <svg viewBox={`0 0 ${width} ${height}`} className="w-full" role="img" aria-label={label}>
        {ticks.map((tick) => {
          const innerHeight = height - padding.top - padding.bottom;
          const y = padding.top + innerHeight - (tick / maxY) * innerHeight;
          return (
            <g key={tick}>
              <line
                x1={padding.left}
                x2={width - padding.right}
                y1={y}
                y2={y}
                className="stroke-border"
                strokeDasharray="3 3"
                strokeWidth={1}
              />
              <text x={padding.left} y={y - 3} className="fill-muted-foreground text-[9px]">
                {tick}
              </text>
            </g>
          );
        })}
        {secondaryPath ? (
          <path d={secondaryPath} fill="none" className="stroke-primary/40" strokeWidth={1.5} strokeDasharray="4 3" />
        ) : null}
        <path d={primaryPath} fill="none" className="stroke-primary" strokeWidth={2} strokeLinejoin="round" />
      </svg>
      <figcaption className="mt-1 flex items-center justify-between text-[10px] text-muted-foreground">
        <span>{data[0]?.label}</span>
        <span className="flex items-center gap-3">
          <span className="flex items-center gap-1">
            <span className="inline-block h-2 w-2 rounded-full bg-primary" />
            {label}
          </span>
          {secondaryPath && secondaryLabel ? (
            <span className="flex items-center gap-1">
              <span className="inline-block h-2 w-2 rounded-full bg-primary/40" />
              {secondaryLabel}
            </span>
          ) : null}
        </span>
        <span>{data[data.length - 1]?.label}</span>
      </figcaption>
    </figure>
  );
}

export function BarList({ data, unit }: { data: { label: string; value: number }[]; unit?: string }) {
  const max = Math.max(1, ...data.map((item) => item.value));
  if (data.length === 0) {
    return <div className="text-xs text-muted-foreground">—</div>;
  }
  return (
    <ul className="space-y-2">
      {data.map((item) => (
        <li key={item.label} className="text-xs">
          <div className="flex items-center justify-between">
            <span className="font-medium">{item.label}</span>
            <span className="tabular-nums text-muted-foreground">
              {item.value}
              {unit ? ` ${unit}` : ""}
            </span>
          </div>
          <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-muted">
            <div
              className="h-full rounded-full bg-primary"
              style={{ width: `${Math.max(3, (item.value / max) * 100)}%` }}
            />
          </div>
        </li>
      ))}
    </ul>
  );
}
