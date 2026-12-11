// Kelly's cycles, newest first, under a heading per day: one line per cycle saying what it
// changed in the book, the whole line a link to the cycle's page, where the LLM's
// proposals and the risk engine's reasons are read symbol by symbol.
import Link from "next/link";
import { DayDivider, LocalClock } from "@/components/LocalTime";
import Pill from "@/components/Pill";
import type { CycleSummary } from "@/lib/api";
import { bookChanges, changeLabel, keptBook } from "@/lib/bookChanges";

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
    <ol className="grid">
      {cycles.map((cycle, i) => {
        // The API lists the newest first: the cycles before this one come after it.
        const older = cycles.slice(i + 1);
        return (
          <li key={cycle.id}>
            <DayDivider iso={cycle.started_at} previous={cycles[i - 1]?.started_at} />
            <CycleRow
              cycle={cycle}
              // The book this cycle changed: the last one a cycle before it traded to. A dry
              // run sent no order, and a cycle that failed before deciding kept nothing.
              before={older.find((c) => c.status !== "dry_run" && c.decisions.length > 0) ?? null}
              previousEquity={older.find((c) => c.equity !== null)?.equity ?? null}
            />
          </li>
        );
      })}
    </ol>
  );
}

function CycleRow({
  cycle,
  before,
  previousEquity,
}: {
  cycle: CycleSummary;
  before: CycleSummary | null;
  previousEquity: number | null;
}) {
  const dry = cycle.status === "dry_run";
  const failed = cycle.status === "failed" || cycle.status === "failed_after_orders";
  const book = keptBook(cycle.decisions);
  const changes = bookChanges(before && keptBook(before.decisions), book);
  const net = [...book.values()].reduce((total, w) => total + w, 0);
  // Rounded as shown (0.01%), so a move that reads "0.00%" is not colored.
  const move =
    cycle.equity !== null && previousEquity
      ? Math.round((cycle.equity / previousEquity - 1) * 10000) / 10000
      : null;
  return (
    <Link
      href={`/cycles/${cycle.id}`}
      className={`group grid grid-cols-[3.5rem_1fr_auto] items-baseline gap-x-4 gap-y-1 rounded-lg px-3 py-2.5 text-sm transition-colors sm:grid-cols-[3.5rem_10rem_1fr_auto] ${
        failed
          ? "bg-amber-50 hover:bg-amber-100 dark:bg-amber-950/40 dark:hover:bg-amber-950/70"
          : "hover:bg-zinc-100 dark:hover:bg-zinc-800/60"
      }`}
    >
      <span className="font-medium tabular-nums text-zinc-900 dark:text-zinc-50">
        <LocalClock iso={cycle.started_at} />
      </span>
      <span className="tabular-nums text-zinc-700 dark:text-zinc-300">
        {cycle.equity !== null &&
          `$${cycle.equity.toLocaleString("en-US", { maximumFractionDigits: 0 })}`}
        {move !== null && (
          <span className={`ml-2 text-xs ${tone(move)}`}>{signedPercent(move, 2)}</span>
        )}
      </span>
      {/* On a phone, the changes go on a second line, under the time and equity. */}
      <span className="order-last col-span-3 flex flex-wrap items-center gap-1.5 sm:order-none sm:col-span-1">
        {cycle.status !== "done" && <Status status={cycle.status} />}
        {dry ? (
          <span className="text-zinc-500">no order sent</span>
        ) : cycle.decisions.length === 0 ? null : changes.length === 0 ? (
          <span className="text-zinc-500">no change</span>
        ) : (
          changes.map((c) => (
            <Pill
              key={c.symbol}
              direction={c.kind === "closed" ? "flat" : c.to > 0 ? "long" : "short"}
            >
              {changeLabel(c)}
            </Pill>
          ))
        )}
        {cycle.error && (
          <span className="w-full truncate text-amber-800 dark:text-amber-300">{cycle.error}</span>
        )}
      </span>
      <span className="text-xs tabular-nums text-zinc-500">
        {!dry && cycle.decisions.length > 0 && <>net {signedPercent(net, 0)} · </>}#{cycle.id}{" "}
        <span
          aria-hidden
          className="inline-block text-zinc-400 transition-transform group-hover:translate-x-0.5"
        >
          ›
        </span>
      </span>
    </Link>
  );
}

function Status({ status }: { status: string }) {
  const colors =
    status === "failed" || status === "failed_after_orders"
      ? "bg-amber-100 text-amber-800 dark:bg-amber-900 dark:text-amber-200"
      : "bg-zinc-200 text-zinc-700 dark:bg-zinc-700 dark:text-zinc-200";
  return (
    <span className={`rounded px-1.5 py-0.5 text-xs font-medium ${colors}`}>
      {STATUS[status] ?? status}
    </span>
  );
}

function tone(value: number): string {
  return value > 0
    ? "text-emerald-600 dark:text-emerald-400"
    : value < 0
      ? "text-red-600 dark:text-red-400"
      : "text-zinc-500";
}

// 0.0009 → "+0.09%", -0.18 → "−18%": the sign beside the color.
function signedPercent(value: number, digits: number): string {
  const rounded = Number((value * 100).toFixed(digits));
  return `${rounded > 0 ? "+" : rounded < 0 ? "−" : ""}${Math.abs(rounded).toFixed(digits)}%`;
}
