"use client";

// A small line chart in plain SVG: one y-axis, 2px lines, end markers with a direct label,
// reference lines (the risk engine's limits), and a crosshair with a tooltip on hover.
// Client-side only for the hover; the data comes ready from the server.
import { useState } from "react";

import { formatWhen, useInBrowser } from "./LocalTime";

export type Series = {
  name: string;
  slot: 1 | 2; // categorical slot of the validated palette, in fixed order
  values: (number | null)[]; // one per x label; null leaves a gap
};

export type Reference = { value: number; label: string };

type Props = {
  times: string[]; // x-axis: one ISO time per point, oldest first, or "now"
  series: Series[];
  references?: Reference[];
  unit: "index" | "percent";
  caption: string; // what the chart shows, for screen readers
};

const WIDTH = 640;
const HEIGHT = 220;
const PAD = { top: 12, right: 72, bottom: 24, left: 44 };

function format(value: number, unit: Props["unit"]): string {
  return unit === "percent" ? `${Number(value.toFixed(1))}%` : value.toFixed(2);
}

export default function LineChart({ times, series, references = [], unit, caption }: Props) {
  const [hover, setHover] = useState<number | null>(null);
  // In the visitor's time zone, once in the browser (LocalTime explains why).
  const inBrowser = useInBrowser();
  const labels = times.map((t) => (t === "now" ? "now" : formatWhen(t, inBrowser)));

  const values = series.flatMap((s) => s.values).filter((v): v is number => v !== null);
  values.push(...references.map((r) => r.value));
  let low = Math.min(...values);
  let high = Math.max(...values);
  if (low === high) {
    low -= 1;
    high += 1;
  }
  // Round steps (1, 2, 2.5 or 5 times a power of ten) so the ticks read 0%, 25%, 50%...
  const rough = (high - low) / 3;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= rough)!;
  low = Math.floor(low / step) * step;
  high = Math.ceil(high / step) * step;

  const plotWidth = WIDTH - PAD.left - PAD.right;
  const plotHeight = HEIGHT - PAD.top - PAD.bottom;
  const x = (i: number) =>
    PAD.left + (labels.length === 1 ? plotWidth / 2 : (i / (labels.length - 1)) * plotWidth);
  const y = (v: number) => PAD.top + ((high - v) / (high - low)) * plotHeight;
  const ticks = Array.from({ length: Math.round((high - low) / step) + 1 }, (_, k) => low + k * step);

  // Direct labels at the line ends, unless two ends are too close to tell apart: then the
  // legend alone names the lines.
  const ends = series
    .map((s) => s.values.findLast((v) => v !== null))
    .filter((v): v is number => v !== undefined && v !== null)
    .map(y);
  const directLabels = ends.every((a, i) => ends.every((b, j) => i === j || Math.abs(a - b) >= 12));

  function onMove(event: React.MouseEvent<SVGRectElement>) {
    const box = event.currentTarget.getBoundingClientRect();
    const ratio = (event.clientX - box.left) / box.width;
    setHover(Math.round(ratio * (labels.length - 1)));
  }

  return (
    <figure className="viz-root relative">
      <style>{`
        .viz-root { --grid: #e4e4e7; --text-secondary: #71717a; --surface-1: #ffffff;
          --series-1: #257de0; --series-2: #f47230; }
        @media (prefers-color-scheme: dark) {
          .viz-root { --grid: #27272a; --text-secondary: #a1a1aa; --surface-1: #0a0a0a;
            --series-1: #338ced; --series-2: #e76624; }
        }
      `}</style>
      <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} className="w-full" role="img" aria-label={caption}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={PAD.left} x2={WIDTH - PAD.right} y1={y(t)} y2={y(t)} stroke="var(--grid)" />
            <text x={PAD.left - 6} y={y(t) + 4} textAnchor="end" fontSize="11" fill="var(--text-secondary)">
              {format(t, unit)}
            </text>
          </g>
        ))}
        {references.map((r) => (
          <g key={r.value}>
            <line
              x1={PAD.left}
              x2={WIDTH - PAD.right}
              y1={y(r.value)}
              y2={y(r.value)}
              stroke="var(--text-secondary)"
              strokeWidth={1}
            />
            <text x={PAD.left + 4} y={y(r.value) - 4} fontSize="11" fill="var(--text-secondary)">
              {r.label}
            </text>
          </g>
        ))}
        <text x={PAD.left} y={HEIGHT - 6} fontSize="11" fill="var(--text-secondary)">
          {labels[0]}
        </text>
        {labels.length > 1 && (
          <text x={WIDTH - PAD.right} y={HEIGHT - 6} textAnchor="end" fontSize="11" fill="var(--text-secondary)">
            {labels[labels.length - 1]}
          </text>
        )}
        {series.map((s) => {
          const color = `var(--series-${s.slot})`;
          const points = s.values.map((v, i) => (v === null ? null : [x(i), y(v)] as const));
          const path = points
            .map((p, i) => (p ? `${i === 0 || !points[i - 1] ? "M" : "L"}${p[0]},${p[1]}` : ""))
            .join("");
          const last = s.values.findLastIndex((v) => v !== null);
          return (
            <g key={s.name}>
              <path d={path} fill="none" stroke={color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
              {last >= 0 && (
                <>
                  <circle cx={x(last)} cy={y(s.values[last]!)} r={4} fill={color} stroke="var(--surface-1)" strokeWidth={2} />
                  {directLabels && (
                    <text x={x(last) + 8} y={y(s.values[last]!) + 4} fontSize="11" fill="currentColor">
                      {s.name}
                    </text>
                  )}
                </>
              )}
            </g>
          );
        })}
        {hover !== null && (
          <line x1={x(hover)} x2={x(hover)} y1={PAD.top} y2={HEIGHT - PAD.bottom} stroke="var(--text-secondary)" />
        )}
        <rect
          x={PAD.left}
          y={PAD.top}
          width={plotWidth}
          height={plotHeight}
          fill="transparent"
          onMouseMove={onMove}
          onMouseLeave={() => setHover(null)}
        />
      </svg>
      {hover !== null && (
        <div
          className="pointer-events-none absolute top-2 rounded border border-zinc-200 bg-white px-2 py-1 text-xs shadow-sm dark:border-zinc-700 dark:bg-zinc-900"
          style={{ left: `${(x(hover) / WIDTH) * 100}%` }}
        >
          <div className="text-zinc-500">{labels[hover]}</div>
          {times[hover] !== "now" && (
            <div className="text-zinc-500">{formatWhen(times[hover], inBrowser, "America/New_York")}</div>
          )}
          {series.map((s) => (
            <div key={s.name} className="flex items-center gap-1.5">
              <span className="inline-block h-0.5 w-3" style={{ background: `var(--series-${s.slot})` }} />
              {s.name}: {s.values[hover] === null ? "n/a" : format(s.values[hover]!, unit)}
            </div>
          ))}
        </div>
      )}
      <figcaption className="mt-2 flex gap-4 text-xs text-zinc-500">
        {series.map((s) => (
          <span key={s.name} className="flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-3" style={{ background: `var(--series-${s.slot})` }} />
            {s.name}
          </span>
        ))}
      </figcaption>
    </figure>
  );
}
