// Kelly's cycles as a chat: for each, what the LLM proposed and what the risk engine kept
// of it. Flat proposals that stayed flat are folded into one line.
import Link from "next/link";
import { DayDivider, LocalClock } from "@/components/LocalTime";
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

// A chat with the agent: one message from Kelly per cycle, saying what it decided, and a
// reply from the risk engine when it changed or bounded something. Oldest at the top,
// newest at the bottom, under a heading per day; the list opens scrolled to the newest.
export default function DecisionTimeline({ cycles }: { cycles: CycleSummary[] }) {
  if (cycles.length === 0) {
    return <p className="text-sm text-zinc-500">No cycle yet.</p>;
  }
  return (
    // column-reverse: the API lists the newest first, and a reversed column both shows it
    // at the bottom and starts scrolled there, with no JavaScript.
    <ol className="flex max-h-[75vh] flex-col-reverse gap-5 overflow-y-auto pr-2 text-sm">
      {cycles.map((cycle, i) => (
        <li key={cycle.id} className="grid gap-2">
          <DayDivider iso={cycle.started_at} previous={cycles[i + 1]?.started_at} />
          {cycle.status === "dry_run" ? <DryRun cycle={cycle} /> : <Messages cycle={cycle} />}
        </li>
      ))}
    </ol>
  );
}

// A dry run decided nothing for real: a notice in the chat, not a message.
function DryRun({ cycle }: { cycle: CycleSummary }) {
  return (
    <p className="text-center text-xs text-zinc-500">
      <Link href={`/cycles/${cycle.id}`} className="hover:underline">
        Cycle {cycle.id}
      </Link>{" "}
      · dry run at <LocalClock iso={cycle.started_at} /> · no order sent
    </p>
  );
}

function Messages({ cycle }: { cycle: CycleSummary }) {
  // A decision matters if the LLM proposed a position or the risk engine kept one.
  const active = cycle.decisions.filter(
    (d) => d.direction !== "flat" || (d.approved_direction ?? "flat") !== "flat",
  );
  const flat = cycle.decisions.filter((d) => !active.includes(d)).map((d) => d.symbol);
  const reviewed = active.filter((d) => d.risk_note || changed(d));
  const failed = cycle.status === "failed" || cycle.status === "failed_after_orders";
  return (
    <>
      <Message
        initial="K"
        avatarClass="bg-gradient-to-br from-sky-500 to-blue-700 text-white"
        author="Kelly"
        cycle={cycle}
        warning={failed}
      >
        {cycle.error && <p className="text-amber-700 dark:text-amber-400">{cycle.error}</p>}
        {active.length > 0 && (
          <ul className="grid gap-0.5 tabular-nums">
            {active.map((d) => (
              <li key={d.symbol}>
                <span className="inline-block w-14 font-medium">{d.symbol}</span>
                {side(d.direction, d.size)}
                <span className="text-zinc-500"> · confidence {d.confidence.toFixed(2)}</span>
              </li>
            ))}
          </ul>
        )}
        {cycle.decisions.length > 0 && (
          <p className="text-zinc-500">
            {active.length === 0
              ? `No edge worth a position: flat on all ${flat.length} symbols.`
              : flat.length > 0 && `Flat on ${flat.join(", ")}.`}
          </p>
        )}
      </Message>
      {reviewed.length > 0 && (
        <Message
          initial="R"
          avatarClass="bg-zinc-300 text-zinc-700 dark:bg-zinc-700 dark:text-zinc-200"
          author="Risk engine"
          cycle={cycle}
        >
          <ul className="grid gap-0.5 tabular-nums">
            {reviewed.map((d) => (
              <li key={d.symbol}>
                <span className="inline-block w-14 font-medium">{d.symbol}</span>
                {changed(d) ? (
                  <>
                    {side(d.direction, d.size)} →{" "}
                    <span className="font-medium">{side(kept(d), d.approved_size ?? 0)}</span>
                  </>
                ) : (
                  "kept"
                )}
                {d.risk_note && <span className="text-zinc-500"> · {d.risk_note}</span>}
              </li>
            ))}
          </ul>
        </Message>
      )}
    </>
  );
}

function Message({
  initial,
  avatarClass,
  author,
  cycle,
  warning = false,
  children,
}: {
  initial: string;
  avatarClass: string;
  author: string;
  cycle: CycleSummary;
  warning?: boolean;
  children: React.ReactNode;
}) {
  return (
    <div className="flex gap-3">
      <span
        aria-hidden
        className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-xs font-semibold ${avatarClass}`}
      >
        {initial}
      </span>
      <div className="min-w-0 max-w-2xl">
        <p className="mb-1 flex flex-wrap items-baseline gap-x-2 text-xs text-zinc-500">
          <span className="font-semibold text-zinc-900 dark:text-zinc-100">{author}</span>
          <LocalClock iso={cycle.started_at} />
          <Link href={`/cycles/${cycle.id}`} className="hover:underline">
            cycle {cycle.id} →
          </Link>
          {cycle.status !== "done" && <span>{STATUS[cycle.status] ?? cycle.status}</span>}
        </p>
        <div
          className={`grid gap-1.5 rounded-2xl rounded-tl-sm px-4 py-3 ${
            warning
              ? "border border-amber-500/40 bg-amber-50 dark:bg-amber-950/30"
              : "bg-zinc-100 dark:bg-zinc-800/70"
          }`}
        >
          {children}
        </div>
      </div>
    </div>
  );
}

// Rows saved before approved_direction existed read the proposed direction.
function kept(d: Decision): string {
  return d.approved_direction ?? d.direction;
}

function changed(d: Decision): boolean {
  return side(d.direction, d.size) !== side(kept(d), d.approved_size ?? 0);
}
