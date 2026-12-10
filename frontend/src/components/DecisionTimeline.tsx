// Kelly's cycles, newest first, under a heading per day: one card per cycle with its
// outcome, the book the risk engine kept, and a link to the cycle's page, where the LLM's
// proposals and the risk engine's reasons are read symbol by symbol.
import Link from "next/link";
import { DayDivider, LocalClock } from "@/components/LocalTime";
import Pill from "@/components/Pill";
import type { CycleSummary, Decision } from "@/lib/api";

// A dry run sends no order and a failed cycle may not finish: both are shown, dimmed.
export const STATUS: Record<string, string> = {
  done: "done",
  dry_run: "dry run",
  running: "running",
  failed: "failed",
  failed_after_orders: "failed after orders",
};

export default function DecisionTimeline({ cycles }: { cycles: CycleSummary[] }) {
  if (cycles.length === 0) {
    return <p className="text-sm text-zinc-500">No cycle yet.</p>;
  }
  return (
    <ol className="grid gap-3">
      {cycles.map((cycle, i) => (
        <li key={cycle.id} className="grid gap-3">
          {/* The API lists the newest first: a day's heading above its first card. */}
          <DayDivider iso={cycle.started_at} previous={cycles[i - 1]?.started_at} />
          <CycleCard cycle={cycle} />
        </li>
      ))}
    </ol>
  );
}

// The side and size the risk engine kept; rows saved before approved_direction existed
// read the proposed direction.
function kept(d: Decision): { direction: string; size: number } {
  const size = d.approved_size ?? 0;
  return { direction: size > 0 ? (d.approved_direction ?? d.direction) : "flat", size };
}

function CycleCard({ cycle }: { cycle: CycleSummary }) {
  const book = cycle.decisions
    .map((d) => ({ symbol: d.symbol, ...kept(d) }))
    .filter((p) => p.direction !== "flat")
    .sort((a, b) => b.size - a.size);
  const gross = book.reduce((total, p) => total + p.size, 0);
  const net = book.reduce((total, p) => total + (p.direction === "short" ? -p.size : p.size), 0);
  const failed = cycle.status === "failed" || cycle.status === "failed_after_orders";
  const dimmed = cycle.status === "dry_run";

  return (
    <article
      className={`grid gap-3 rounded-xl border p-4 text-sm ${
        failed
          ? "border-amber-500/40 bg-amber-50 dark:bg-amber-950/30"
          : "border-zinc-200 dark:border-zinc-800"
      } ${dimmed ? "opacity-70" : ""}`}
    >
      <header className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h3 className="font-semibold">Cycle {cycle.id}</h3>
        <span className="text-zinc-500 tabular-nums">
          <LocalClock iso={cycle.started_at} />
        </span>
        <Status status={cycle.status} />
        {cycle.equity !== null && (
          <span className="text-zinc-500 tabular-nums">
            equity ${cycle.equity.toLocaleString("en-US", { maximumFractionDigits: 0 })}
          </span>
        )}
        <Link
          href={`/cycles/${cycle.id}`}
          className="ml-auto rounded-lg border border-zinc-300 px-3 py-1 text-xs font-medium text-sky-700 transition-colors hover:bg-sky-50 dark:border-zinc-700 dark:text-sky-400 dark:hover:bg-sky-950/40"
        >
          View cycle →
        </Link>
      </header>

      {cycle.error && <p className="text-amber-700 dark:text-amber-400">{cycle.error}</p>}

      {cycle.decisions.length > 0 &&
        (book.length === 0 ? (
          <p className="text-zinc-500">
            {dimmed ? "Would have stayed flat" : "Flat"}: no edge worth a position on the{" "}
            {cycle.decisions.length} symbols.
          </p>
        ) : (
          <div className="grid gap-2">
            <p className="text-xs text-zinc-500">
              {dimmed ? "Book it would have kept" : "Book kept"} · {book.length} positions ·
              gross {percent(gross)} · net {net >= 0 ? "+" : "−"}
              {percent(Math.abs(net))}
            </p>
            <ul className="flex flex-wrap gap-1.5">
              {book.map((p) => (
                <li key={p.symbol}>
                  <Pill direction={p.direction}>
                    {p.symbol} {p.direction} {percent(p.size)}
                  </Pill>
                </li>
              ))}
            </ul>
          </div>
        ))}
    </article>
  );
}

function Status({ status }: { status: string }) {
  const colors =
    status === "done"
      ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
      : status === "failed" || status === "failed_after_orders"
        ? "bg-amber-500/15 text-amber-700 dark:text-amber-300"
        : "bg-zinc-500/15 text-zinc-600 dark:text-zinc-400";
  return (
    <span className={`rounded px-1.5 py-0.5 text-xs font-medium ${colors}`}>
      {STATUS[status] ?? status}
    </span>
  );
}

function percent(value: number): string {
  return `${(value * 100).toFixed(1)}%`;
}
