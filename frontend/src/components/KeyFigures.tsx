// The overview's headline numbers: how much Kelly has made, what is at stake now, how
// exposed it is, and what its last cycle did. Each is a big number with one line of detail.
import Link from "next/link";
import { STATUS } from "@/components/DecisionTimeline";
import LocalTime from "@/components/LocalTime";
import type { CycleSummary, Portfolio } from "@/lib/api";

export default function KeyFigures({ cycles, now }: { cycles: CycleSummary[]; now: Portfolio }) {
  // Oldest first, only cycles that read the account, as the equity chart.
  const measured = cycles.filter((c) => c.equity !== null).reverse();
  const first = measured[0];
  const spyFirst = measured.find((c) => c.spy !== null);
  // SPY now, like Kelly's equity; the last cycle's price if Alpaca's market data failed.
  const spyLast = now.spy ?? measured.findLast((c) => c.spy !== null)?.spy ?? null;
  const last = cycles[0]; // the newest, even if it failed before reading the account

  const pnl = first ? now.equity - first.equity! : null;
  const unrealized = now.positions.reduce((total, p) => total + (p.position.unrealized_pl ?? 0), 0);
  const longs = now.positions.filter((p) => p.position.side === "long").length;
  const taken = last
    ? last.decisions.filter((d) => (d.approved_direction ?? d.direction) !== "flat").length
    : 0;

  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      <Figure
        label="P&L since the start"
        value={pnl === null ? "–" : dollars(pnl)}
        tone={pnl}
        detail={
          first && pnl !== null ? (
            <>
              {signedPercent(pnl / first.equity!)} since <LocalTime iso={first.started_at} />
              {spyFirst && spyLast !== null && (
                <> · SPY {signedPercent(spyLast / spyFirst.spy! - 1)}</>
              )}
            </>
          ) : (
            "no cycle yet"
          )
        }
      />
      <Figure
        label="Unrealized P&L"
        value={dollars(unrealized)}
        tone={unrealized}
        detail={
          now.positions.length === 0
            ? "flat: no open position"
            : `${now.positions.length} positions: ${longs} long, ${now.positions.length - longs} short`
        }
      />
      <Figure
        label="Exposure"
        value={`${percent(now.gross)} gross`}
        detail={`net ${signedPercent(now.net)} · limits ${percent(now.max_gross)} and ±${percent(now.max_net)}`}
      />
      <Figure
        label="Last cycle"
        value={
          last ? (
            <Link href={`/cycles/${last.id}`} className="hover:underline">
              #{last.id} {STATUS[last.status] ?? last.status}
            </Link>
          ) : (
            "–"
          )
        }
        detail={
          last ? (
            <>
              <LocalTime iso={last.started_at} /> · {taken} position{taken === 1 ? "" : "s"} in the book
            </>
          ) : (
            "no cycle yet"
          )
        }
      />
    </div>
  );
}

// tone: the sign colors the value (with its + or −, so not by color alone).
export function Figure({
  label,
  value,
  detail,
  tone = null,
}: {
  label: string;
  value: React.ReactNode;
  detail: React.ReactNode;
  tone?: number | null;
}) {
  const color =
    tone === null || tone === 0
      ? "text-zinc-900 dark:text-zinc-100"
      : tone > 0
        ? "text-emerald-600 dark:text-emerald-400"
        : "text-red-600 dark:text-red-400";
  return (
    <div className="rounded-xl border border-zinc-200 bg-zinc-50 p-5 dark:border-zinc-800 dark:bg-zinc-900/60">
      <p className="text-sm text-zinc-500">{label}</p>
      <p className={`mt-1 text-3xl font-semibold tabular-nums tracking-tight ${color}`}>{value}</p>
      <p className="mt-2 text-sm text-zinc-500">{detail}</p>
    </div>
  );
}

function dollars(value: number): string {
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return `${sign}$${Math.abs(value).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function percent(value: number): string {
  return `${(value * 100).toFixed(1)}%`;
}

function signedPercent(value: number): string {
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return `${sign}${Math.abs(value * 100).toFixed(2)}%`;
}
