"use client";

// Timestral's forecast for one symbol as a fan: the last closes, then, for each session
// hour ahead, its median and its 50%, 80% and 90% ranges, nested in one hue from dark to
// light. The agent's target and invalidation are drawn when it took a position, and the
// real closes of the hours ahead once they are known: what happened. Plain SVG
// like LineChart, with a crosshair and a tooltip on hover.
import { useState } from "react";

import { formatWhen, useInBrowser } from "./LocalTime";

// What the journal keeps of a forecast (backend/src/kelly/pipeline.py, D-046).
export type ForecastRecord = {
  closes: [string, number][];
  forecast: {
    time: string;
    q05: number;
    q10: number;
    q25: number;
    q50: number;
    q75: number;
    q90: number;
    q95: number;
  }[];
};

type Props = {
  symbol: string;
  record: ForecastRecord;
  target?: number | null; // the agent's, when it took a position
  invalidation?: number | null;
  caption?: boolean; // false where the symbol is already named, as in a card's header
  actuals?: [string, number][]; // the real closes of the hours ahead, once known
};

const WIDTH = 360;
const HEIGHT = 200;
const PAD = { top: 12, right: 8, bottom: 22, left: 48 };

// Outer to inner, so the inner ranges are drawn on top.
const RANGES = [
  { name: "90%", low: "q05", high: "q95", opacity: 0.15 },
  { name: "80%", low: "q10", high: "q90", opacity: 0.25 },
  { name: "50%", low: "q25", high: "q75", opacity: 0.4 },
] as const;

export default function FanChart({
  symbol,
  record,
  target,
  invalidation,
  caption = true,
  actuals = [],
}: Props) {
  const [hover, setHover] = useState<number | null>(null);
  const inBrowser = useInBrowser();
  const { closes, forecast } = record;
  // One step per session hour: nights and weekends are not drawn, as Timestral reads bars.
  const times = [...closes.map(([t]) => t), ...forecast.map((f) => f.time)];
  // The journal names a bar by its start (9:00 for 9:00–10:00), but its price is the close,
  // an hour later: shown at the bar's end, so the axis reads "the price at that time".
  const ends = times.map((t) => new Date(Date.parse(t) + 3_600_000).toISOString());
  const last = closes.length - 1; // the fan opens from the last close
  // Each real close at its hour's place in the fan (times compared as instants: the API
  // and the journal write UTC differently).
  const happened = new Map(
    actuals.flatMap(([t, v]) => {
      const k = forecast.findIndex((f) => Date.parse(f.time) === Date.parse(t));
      return k < 0 ? [] : [[last + 1 + k, v] as const];
    }),
  );

  const references = [
    target != null && { value: target, label: `target ${target.toFixed(2)}` },
    invalidation != null && { value: invalidation, label: `invalidation ${invalidation.toFixed(2)}` },
  ].filter((r): r is { value: number; label: string } => Boolean(r));
  const values = [
    ...closes.map(([, v]) => v),
    ...forecast.flatMap((f) => [f.q05, f.q95]),
    ...references.map((r) => r.value),
    ...happened.values(),
  ];
  let low = Math.min(...values);
  let high = Math.max(...values);
  // Round steps, as in LineChart, so the ticks read 720, 725, 730...
  const rough = (high - low) / 3 || 1;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= rough)!;
  low = Math.floor(low / step) * step;
  high = Math.ceil(high / step) * step;
  const ticks = Array.from({ length: Math.round((high - low) / step) + 1 }, (_, k) => low + k * step);

  const plotWidth = WIDTH - PAD.left - PAD.right;
  const plotHeight = HEIGHT - PAD.top - PAD.bottom;
  const x = (i: number) => PAD.left + (i / (times.length - 1)) * plotWidth;
  const y = (v: number) => PAD.top + ((high - v) / (high - low)) * plotHeight;
  const lastClose = closes[last][1];

  // A band from the last close (where it is zero wide) through each hour ahead.
  function band(lowKey: string, highKey: string): string {
    const q = (f: ForecastRecord["forecast"][number], key: string) => f[key as keyof typeof f] as number;
    const top = forecast.map((f, k) => `L${x(last + 1 + k)},${y(q(f, highKey))}`).join("");
    const bottom = forecast
      .map((f, k) => `L${x(last + 1 + k)},${y(q(f, lowKey))}`)
      .reverse()
      .join("");
    return `M${x(last)},${y(lastClose)}${top}${bottom}Z`;
  }
  const history = closes.map(([, v], i) => `${i === 0 ? "M" : "L"}${x(i)},${y(v)}`).join("");
  const median =
    `M${x(last)},${y(lastClose)}` + forecast.map((f, k) => `L${x(last + 1 + k)},${y(f.q50)}`).join("");

  function onMove(event: React.MouseEvent<SVGRectElement>) {
    const box = event.currentTarget.getBoundingClientRect();
    setHover(Math.round(((event.clientX - box.left) / box.width) * (times.length - 1)));
  }
  const ahead = hover !== null && hover > last ? forecast[hover - last - 1] : null;
  const actual = hover !== null ? happened.get(hover) : undefined;
  // From the last close through the known hours, in the order they came.
  const realized = [...happened].sort(([a], [b]) => a - b);
  const realizedPath =
    `M${x(last)},${y(lastClose)}` + realized.map(([i, v]) => `L${x(i)},${y(v)}`).join("");

  return (
    <figure className="viz-root relative">
      <style>{`
        .viz-root { --grid: #e4e4e7; --text-secondary: #71717a; --surface-1: #ffffff;
          --series-1: #257de0; }
        @media (prefers-color-scheme: dark) {
          .viz-root { --grid: #27272a; --text-secondary: #a1a1aa; --surface-1: #0a0a0a;
            --series-1: #338ced; }
        }
      `}</style>
      {caption && <figcaption className="mb-1 text-sm font-medium">{symbol}</figcaption>}
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="w-full"
        role="img"
        aria-label={`${symbol}: the last ${closes.length} hourly closes and Timestral's forecast for the next ${forecast.length} session hours`}
      >
        {ticks.map((t) => (
          <g key={t}>
            <line x1={PAD.left} x2={WIDTH - PAD.right} y1={y(t)} y2={y(t)} stroke="var(--grid)" />
            <text x={PAD.left - 6} y={y(t) + 4} textAnchor="end" fontSize="11" fill="var(--text-secondary)">
              {Number(t.toFixed(2))}
            </text>
          </g>
        ))}
        {/* Where the cycle ran: the past on the left, the forecast on the right. */}
        <line x1={x(last)} x2={x(last)} y1={PAD.top} y2={HEIGHT - PAD.bottom} stroke="var(--grid)" />
        <text x={PAD.left} y={HEIGHT - 6} fontSize="11" fill="var(--text-secondary)">
          {formatWhen(ends[0], inBrowser)}
        </text>
        <text x={WIDTH - PAD.right} y={HEIGHT - 6} textAnchor="end" fontSize="11" fill="var(--text-secondary)">
          +{forecast.length} h
        </text>
        {RANGES.map((r) => (
          <path key={r.name} d={band(r.low, r.high)} fill="var(--series-1)" fillOpacity={r.opacity} />
        ))}
        {references.map((r) => (
          <g key={r.label}>
            <line
              x1={PAD.left}
              x2={WIDTH - PAD.right}
              y1={y(r.value)}
              y2={y(r.value)}
              stroke="var(--text-secondary)"
              strokeDasharray="4 3"
            />
            {/* A halo of the surface so the price line does not cross the label out. */}
            <text
              x={PAD.left + 4}
              y={y(r.value) - 4}
              fontSize="11"
              fill="var(--text-secondary)"
              stroke="var(--surface-1)"
              strokeWidth={3}
              paintOrder="stroke"
            >
              {r.label}
            </text>
          </g>
        ))}
        <path d={history} fill="none" stroke="currentColor" strokeWidth={2} strokeLinejoin="round" />
        <path d={median} fill="none" stroke="var(--series-1)" strokeWidth={2} strokeLinejoin="round" />
        {/* What happened: the closes' own ink, dashed, with a dot ringed by the surface at
            each known hour so it reads over the bands. */}
        {realized.length > 0 && (
          <path
            d={realizedPath}
            fill="none"
            stroke="currentColor"
            strokeWidth={2}
            strokeDasharray="3 3"
            strokeLinejoin="round"
          />
        )}
        {realized.map(([i, v]) => (
          <circle key={i} cx={x(i)} cy={y(v)} r={4} fill="currentColor" stroke="var(--surface-1)" strokeWidth={2} />
        ))}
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
          className="pointer-events-none absolute top-6 z-10 whitespace-nowrap rounded border border-zinc-200 bg-white px-2 py-1 text-xs tabular-nums shadow-sm dark:border-zinc-700 dark:bg-zinc-900"
          style={
            x(hover) > WIDTH / 2
              ? { right: `${100 - (x(hover) / WIDTH) * 100}%` }
              : { left: `${(x(hover) / WIDTH) * 100}%` }
          }
        >
          <div className="text-zinc-500">{formatWhen(ends[hover], inBrowser)}</div>
          {ahead ? (
            <>
              {actual !== undefined && <div className="font-medium">actual {actual.toFixed(2)}</div>}
              <div>median {ahead.q50.toFixed(2)}</div>
              {[...RANGES].reverse().map((r) => (
                <div key={r.name}>
                  {r.name}: {ahead[r.low].toFixed(2)} – {ahead[r.high].toFixed(2)}
                </div>
              ))}
            </>
          ) : (
            <div>close {closes[hover][1].toFixed(2)}</div>
          )}
        </div>
      )}
    </figure>
  );
}

// One legend for all the fans of a page.
export function FanLegend() {
  return (
    <div className="viz-root flex flex-wrap items-center gap-4 text-xs text-zinc-500">
      <span className="flex items-center gap-1.5">
        <span className="inline-block h-0.5 w-3 bg-current" />
        hourly closes
      </span>
      <span className="flex items-center gap-1.5">
        <span className="inline-block h-0.5 w-3" style={{ background: "var(--series-1)" }} />
        median forecast
      </span>
      {[...RANGES].reverse().map((r) => (
        <span key={r.name} className="flex items-center gap-1.5">
          <span
            className="inline-block h-3 w-3 rounded-sm"
            style={{ background: "var(--series-1)", opacity: r.opacity }}
          />
          {r.name} range
        </span>
      ))}
      <span className="flex items-center gap-1.5">
        <span className="inline-block h-2 w-2 rounded-full bg-current" />
        what happened (once the hour has closed)
      </span>
      <span className="flex items-center gap-1.5">
        <span className="inline-block w-3 border-t border-dashed border-current" />
        the agent&apos;s target and invalidation
      </span>
    </div>
  );
}
