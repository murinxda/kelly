// Kelly's cycles, newest first: for each, what the LLM proposed and what the risk engine
// kept of it. Flat proposals that stayed flat are folded into one line.
import Link from "next/link";
import LocalTime from "@/components/LocalTime";
import type { CycleSummary, Decision } from "@/lib/api";

// A dry run sends no order and a failed cycle may not finish: both are shown, dimmed.
export const STATUS: Record<string, string> = {
  done: "done",
  dry_run: "dry run",
  running: "running",
  failed: "failed",
  failed_after_orders: "failed after orders",
};

function side(direction: string, size: number): string {
  return direction === "flat" ? "flat" : `${direction} ${(size * 100).toFixed(1)}%`;
}

export function Change({ d }: { d: Decision }) {
  const proposed = side(d.direction, d.size);
  // Rows saved before approved_direction existed read the proposed direction.
  const kept = side(d.approved_direction ?? d.direction, d.approved_size ?? 0);
  const changed = proposed !== kept;
  return (
    <li className="grid grid-cols-[3.5rem_1fr] gap-x-3 tabular-nums">
      <span className="font-medium">{d.symbol}</span>
      <span>
        {proposed}
        {changed && (
          <>
            {" → "}
            <span className="font-medium">{kept}</span>
          </>
        )}
        {d.risk_note && <span className="text-zinc-500"> · {d.risk_note}</span>}
      </span>
    </li>
  );
}

// Three cycles a day: the overview shows the last ten, about three days.
const SHOWN = 10;

export default function DecisionTimeline({ cycles }: { cycles: CycleSummary[] }) {
  if (cycles.length === 0) {
    return <p className="text-sm text-zinc-500">No cycle yet.</p>;
  }
  return (
    <>
    <ol className="grid gap-4 text-sm">
      {cycles.slice(0, SHOWN).map((cycle) => {
        // A decision matters if the LLM proposed a position or the risk engine kept one.
        const active = cycle.decisions.filter(
          (d) => d.direction !== "flat" || (d.approved_direction ?? "flat") !== "flat",
        );
        const flat = cycle.decisions.filter((d) => !active.includes(d)).map((d) => d.symbol);
        const dimmed = cycle.status !== "done" && cycle.status !== "running";
        return (
          <li
            key={cycle.id}
            className={`border-l-2 border-zinc-200 pl-4 dark:border-zinc-800 ${dimmed ? "opacity-60" : ""}`}
          >
            <div className="flex flex-wrap items-baseline gap-x-3 text-zinc-500">
              <Link
                href={`/cycles/${cycle.id}`}
                className="font-medium text-zinc-900 underline-offset-4 hover:underline dark:text-zinc-100"
              >
                Cycle {cycle.id}
              </Link>
              <LocalTime iso={cycle.started_at} />
              <span>{STATUS[cycle.status] ?? cycle.status}</span>
              {cycle.equity !== null && (
                <span className="tabular-nums">
                  equity {cycle.equity.toLocaleString("en-US", { style: "currency", currency: "USD" })}
                </span>
              )}
            </div>
            {cycle.error && <p className="mt-1 text-amber-600">{cycle.error}</p>}
            {/* A dry run decided nothing for real: one line, its decisions left out. */}
            {cycle.status !== "dry_run" && active.length > 0 && (
              <ul className="mt-2 grid gap-1">
                {active.map((d) => (
                  <Change key={d.symbol} d={d} />
                ))}
              </ul>
            )}
            {cycle.status !== "dry_run" && flat.length > 0 && <p className="mt-1 text-zinc-500">flat: {flat.join(", ")}</p>}
          </li>
        );
      })}
    </ol>
    {cycles.length > SHOWN && (
      <p className="mt-3 text-xs text-zinc-500">
        The last {SHOWN} of {cycles.length} cycles.
      </p>
    )}
    </>
  );
}
