// The book now, one row per position, each with the thesis Kelly holds it for (D-044).
// A row opens (plain <details>, no JavaScript) to show the agent's reasoning.
import LocalTime from "@/components/LocalTime";
import type { HeldPosition } from "@/lib/api";

function percent(value: number): string {
  return `${(value * 100).toFixed(1)}%`;
}

function dollars(value: number): string {
  const sign = value > 0 ? "+" : value < 0 ? "−" : "";
  return `${sign}$${Math.abs(value).toLocaleString("en-US", { maximumFractionDigits: 2 })}`;
}

// A gain in green, a loss in red, as the key figures; the sign stays for who cannot tell
// the colors apart.
export function pnlColor(value: number | null | undefined): string {
  if (!value) return "";
  return value > 0 ? "text-emerald-600 dark:text-emerald-400" : "text-red-600 dark:text-red-400";
}

// Decimal prices arrive as text from the API.
function price(value: string | null | undefined): string {
  return value ? Number(value).toFixed(2) : "–";
}

function stopText(stop: HeldPosition["stop"]): string {
  return stop ? `trail ${stop.trail_percent}%` : "none";
}

export default function PositionsTable({
  positions,
  equity,
}: {
  positions: HeldPosition[];
  equity: number;
}) {
  if (positions.length === 0) {
    return <p className="text-sm text-zinc-500">Flat: no open position.</p>;
  }
  return (
    <div className="text-sm">
      <div className="grid grid-cols-[0.75rem_3.5rem_3rem_3.5rem_1fr] md:grid-cols-[1rem_4rem_4rem_4rem_6rem_6rem_1fr] gap-2 border-b border-zinc-200 pb-2 md:gap-3 text-xs text-zinc-500 dark:border-zinc-800">
        <span />
        <span>Symbol</span>
        <span>Side</span>
        <span className="text-right">Weight</span>
        <span className="text-right">Unrealized</span>
        <span className="hidden text-right md:block">Stop</span>
        <span className="hidden md:block">Thesis</span>
      </div>
      {positions.map(({ position, stop, thesis, closed_in }) => (
        <details key={position.symbol} className="group border-b border-zinc-100 dark:border-zinc-900">
          <summary className="grid cursor-pointer list-none grid-cols-[0.75rem_3.5rem_3rem_3.5rem_1fr] md:grid-cols-[1rem_4rem_4rem_4rem_6rem_6rem_1fr] items-baseline gap-x-2 gap-y-1 py-2 md:gap-x-3 tabular-nums">
            {/* Opens to the agent's reasoning. */}
            <span className="text-zinc-400 transition-transform group-open:rotate-90">›</span>
            <span className="font-medium">{position.symbol}</span>
            <span>{position.side}</span>
            <span className="text-right">{percent(Math.abs(position.market_value) / equity)}</span>
            <span className={`text-right ${pnlColor(position.unrealized_pl)}`}>
              {position.unrealized_pl == null ? "–" : dollars(position.unrealized_pl)}
            </span>
            {/* The trailing stop resting at Alpaca: it follows the best price since entry. A
                column on a wide screen, at the start of the second line on a phone. */}
            <span className="hidden text-right md:block">{stopText(stop)}</span>
            {/* Its own line on a narrow screen, a column on a wide one. */}
            <span className="col-span-full col-start-2 text-zinc-500 md:col-span-1 md:col-start-auto">
              <span className="md:hidden">stop: {stopText(stop)} · </span>
              {thesis ? (
                <>
                  cycle {thesis.cycle_id}, confidence {thesis.confidence.toFixed(2)}
                  {thesis.expires_at && (
                    <>
                      , until <LocalTime iso={thesis.expires_at} />
                    </>
                  )}
                </>
              ) : closed_in != null ? (
                // A flat decision whose close filled partly or was never sent: the next
                // cycle closes the rest (D-057).
                `closing: cycle ${closed_in} decided flat, the position is not closed yet`
              ) : (
                "no thesis: not opened by Kelly"
              )}
            </span>
          </summary>
          {thesis && (
            <div className="mb-3 ml-7 grid gap-2 text-zinc-600 dark:text-zinc-400">
              {thesis.thesis && <p className="text-zinc-900 dark:text-zinc-100">{thesis.thesis}</p>}
              <p>{thesis.rationale}</p>
              <p className="text-xs tabular-nums">
                Target {price(thesis.target)} · invalidation {price(thesis.invalidation)} ·
                horizon {thesis.horizon_hours ?? "–"} h
                {thesis.risk_note && <> · risk engine: {thesis.risk_note}</>}
              </p>
            </div>
          )}
        </details>
      ))}
    </div>
  );
}
