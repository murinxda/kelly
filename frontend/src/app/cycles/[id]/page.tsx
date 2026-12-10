// One cycle in full: what Kelly saw (Timestral's signals, its book), what the LLM proposed
// and what the risk engine made of each submission, and the orders that followed.
import Link from "next/link";
import { notFound } from "next/navigation";
import { Suspense } from "react";
import Conversation from "@/components/Conversation";
import { STATUS } from "@/components/DecisionTimeline";
import FanChart, { FanLegend, type ForecastRecord } from "@/components/FanChart";
import { Figure } from "@/components/KeyFigures";
import LocalTime, { LocalDateTime } from "@/components/LocalTime";
import Pill from "@/components/Pill";
import Section, { Unavailable } from "@/components/Section";
import { getCycle, type CycleDetail } from "@/lib/api";
import { isStop, orderStatus } from "@/lib/orderStatus";
import { explainNotes } from "@/lib/riskNotes";

// The journal keeps these as JSON (backend/src/kelly/cycle.py): their shape is not in the
// OpenAPI schema, so it is written here.
type Signal = {
  last_close: number;
  price: number;
  median_return: number;
  p_up: number;
  range_width: number;
};
type Verdict = {
  symbol: string;
  direction: string;
  size: number;
  approved_size: number;
  notes: string[];
};
type Submission = { targets: { symbol: string }[]; verdicts?: Verdict[] };

export default function CyclePage({ params }: { params: Promise<{ id: string }> }) {
  // The id is only known when the page is asked for: the cycle is read then (then cached).
  return (
    <Suspense fallback={<p className="text-sm text-zinc-500">Loading the cycle…</p>}>
      <Cycle params={params} />
    </Suspense>
  );
}

async function Cycle({ params }: { params: Promise<{ id: string }> }) {
  const id = Number((await params).id);
  if (!Number.isInteger(id)) notFound();
  const result = await getCycle(id);
  if (!result.ok) {
    if (result.error.endsWith("HTTP 404")) notFound();
    return <Unavailable error={result.error} />;
  }
  const { cycle, decisions, orders, actuals } = result.data;
  const inputs = cycle.inputs as {
    signals?: Record<string, Signal>;
    forecasts?: Record<string, ForecastRecord>; // kept since D-046
    equity?: number;
    market_open?: boolean;
    positions?: { symbol: string; market_value: number }[];
  };
  const output = cycle.llm_output as {
    submissions?: Submission[];
    transcript?: React.ComponentProps<typeof Conversation>["transcript"]; // since D-047
  } | null;
  const submissions = output?.submissions ?? [];
  const transcript = output?.transcript;

  return (
    <div className="grid gap-6">
      <header className="grid gap-1">
        <Link href="/cycles" className="text-sm text-zinc-500 hover:underline">
          ← All cycles
        </Link>
        <h2 className="text-2xl font-semibold tracking-tight">
          Cycle {cycle.id} · <LocalDateTime iso={cycle.started_at} />
        </h2>
        <p className="text-sm text-zinc-500">
          Status: {STATUS[cycle.status] ?? cycle.status}
          {cycle.finished_at && <> · Duration: {duration(cycle.started_at, cycle.finished_at)}</>}
        </p>
        {cycle.error && <p className="text-sm text-amber-600">{cycle.error}</p>}
      </header>

      <Figures inputs={inputs} decisions={decisions} orders={orders} />

      {inputs.signals ? (
          <Cards
            signals={inputs.signals}
            forecasts={inputs.forecasts}
            decisions={decisions}
            orders={orders}
            actuals={actuals}
            before={weights(inputs.positions, inputs.equity)}
          />
        ) : (
          <Empty>No forecast.</Empty>
        )}

      {/* The whole loop, for the cycles that kept it; it holds the prompt and the
          submissions, shown apart below for the older cycles. */}
      {transcript && (
        <Section title="The agent's loop">
          <Conversation prompt={cycle.prompt} transcript={transcript} />
        </Section>
      )}

      {/* One submission is the book above; more show how the LLM answered the verdicts. */}
      {!transcript && submissions.length > 1 && (
        <Section title="Submissions to the risk engine">
          <Submissions submissions={submissions} />
        </Section>
      )}

      {!transcript && cycle.prompt && (
        <details className="rounded-xl border border-zinc-200 bg-zinc-50 p-5 dark:border-zinc-800 dark:bg-zinc-900/60">
          <summary className="cursor-pointer text-base font-semibold text-zinc-900 dark:text-zinc-100">
            The prompt the LLM read
          </summary>
          <pre className="mt-3 overflow-x-auto text-xs leading-relaxed">{cycle.prompt}</pre>
        </details>
      )}
    </div>
  );
}

// The cycle in four numbers: what Kelly had, whether it could trade, how exposed the book
// was before and after, and what reached Alpaca.
function Figures({
  inputs,
  decisions,
  orders,
}: {
  inputs: {
    equity?: number;
    market_open?: boolean;
    positions?: { symbol: string; market_value: number }[];
  };
  decisions: CycleDetail["decisions"];
  orders: CycleDetail["orders"];
}) {
  const { equity, positions } = inputs;
  // Before: the book the cycle found, as the cycles list measures it (timeline.py).
  // market_value is signed: negative for a short.
  const before =
    equity && positions ? positions.map((p) => p.market_value / equity) : null;
  const book = weights(positions, equity);
  // After: the weight the risk engine approved where an order of the symbol filled; the
  // book as it was elsewhere (a dry run, an opening skipped, a cycle that failed first).
  const after = decisions.map((d) => {
    if (!traded(orders, d.symbol)) return book?.get(d.symbol) ?? 0;
    const direction = d.approved_direction ?? d.direction;
    const size = d.approved_size ?? 0;
    return direction === "short" ? -size : direction === "long" ? size : 0;
  });
  const gross = (w: number[]) => w.reduce((t, x) => t + Math.abs(x), 0);
  const net = (w: number[]) => w.reduce((t, x) => t + x, 0);
  const filled = orders.filter(({ fills }) => fills.length > 0).length;

  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      <Figure
        label="Equity"
        value={
          equity === undefined
            ? "–"
            : equity.toLocaleString("en-US", { style: "currency", currency: "USD" })
        }
        detail="as the cycle read it"
      />
      <Figure
        label="Market"
        value={inputs.market_open === undefined ? "–" : inputs.market_open ? "Open" : "Closed"}
        detail={inputs.market_open === false ? "positions kept as they are" : "Kelly could trade"}
      />
      <Figure
        label="Gross exposure"
        value={
          before && decisions.length > 0
            ? `${percent(gross(before), 0)} → ${percent(gross(after), 0)}`
            : "–"
        }
        detail={
          before && decisions.length > 0
            ? `net ${signed(net(before))} → ${signed(net(after))} (before → after)`
            : "no book recorded"
        }
      />
      <Figure
        label="Orders"
        value={orders.length}
        detail={orders.length === 0 ? "nothing sent" : `${filled} filled, ${orders.length - filled} not`}
      />
    </div>
  );
}

// One card per symbol, the ones Kelly holds or takes first: what Timestral forecast for
// it, as numbers and as a fan (each fan has its own price scale).
function Cards({
  signals,
  forecasts,
  decisions,
  orders,
  before,
  actuals,
}: {
  signals: Record<string, Signal>;
  forecasts?: Record<string, ForecastRecord>; // kept since D-046
  decisions: CycleDetail["decisions"];
  orders: CycleDetail["orders"];
  before: Map<string, number> | null; // each position's signed weight as the cycle found it
  actuals: CycleDetail["actuals"];
}) {
  const bySymbol = new Map(decisions.map((d) => [d.symbol, d]));
  const held = (symbol: string) => {
    const d = bySymbol.get(symbol);
    return d !== undefined && (d.approved_direction ?? d.direction) !== "flat";
  };
  // The symbols held before or after first; those flat throughout, closed, last.
  const moved = (symbol: string) => held(symbol) || (before?.get(symbol) ?? 0) !== 0;
  const symbols = Object.keys(signals).sort((a, b) => Number(moved(b)) - Number(moved(a)));
  return (
    <div className="grid gap-4">
      {forecasts ? (
        <FanLegend />
      ) : (
        <Empty>No fan: this cycle ran before the journal kept the forecasts (D-046).</Empty>
      )}
      {symbols.map((symbol) => {
        const s = signals[symbol];
        const d = bySymbol.get(symbol);
        const positioned = held(symbol);
        const fan = forecasts?.[symbol];
        const mine = orders.filter(({ order }) => order.symbol === symbol);
        // The position as the cycle found it, what Kelly asked, and what the risk engine
        // kept, in the same words ("long 5%") so they can be compared.
        const was = before ? weight(before.get(symbol) ?? 0) : null;
        const asked = d ? side(d.direction, d.size) : null;
        const now = d ? side(d.approved_direction ?? d.direction, d.approved_size ?? 0) : "flat";
        // Flat before and after: nothing happened, the card starts closed.
        const still = now === "flat" && (was ?? "flat") === "flat";
        // Approved but no order of it filled (a dry run, an opening skipped, a cycle that
        // failed first): the book did not change, so the pill is grey and says so.
        const untraded = was !== null && was !== now && !traded(orders, symbol);
        return (
          <details
            key={symbol}
            open={!still}
            className="group rounded-xl border border-zinc-200 bg-zinc-50 p-5 dark:border-zinc-800 dark:bg-zinc-900/60"
          >
            <summary className="flex cursor-pointer list-none flex-wrap items-baseline gap-3">
              <span className="text-zinc-400 transition-transform group-open:rotate-90">▸</span>
              <h3 className="text-lg font-semibold">{symbol}</h3>
              <Pill direction={d && !untraded ? (d.approved_direction ?? d.direction) : "flat"}>
                {was && was !== now ? `${was} → ${now}` : now}
                {untraded && " · not traded"}
              </Pill>
              {/* Said only where the risk engine did not give Kelly what it asked. */}
              {asked && asked !== now && (
                <span className="text-sm tabular-nums text-zinc-500">Kelly asked {asked}</span>
              )}
            </summary>
            <div className="mt-4 grid gap-4">
              {/* With no fan, the decision and the numbers take the whole width. */}
              <div className={fan ? "grid gap-6 md:grid-cols-[minmax(0,26rem)_1fr]" : "grid gap-4"}>
                {fan && (
                  <FanChart
                    symbol={symbol}
                    caption={false}
                    record={fan}
                    target={positioned && d?.target ? Number(d.target) : null}
                    invalidation={positioned && d?.invalidation ? Number(d.invalidation) : null}
                    actuals={actuals?.[symbol]}
                  />
                )}
                <div className="grid content-start gap-4 text-sm">
                  {d?.thesis && (
                    <div>
                      <p className="text-xs text-zinc-500">Kelly&apos;s thesis</p>
                      <p>{d.thesis}</p>
                    </div>
                  )}
                  {d?.risk_note && (
                    <div>
                      <p className="text-xs text-zinc-500">Risk engine</p>
                      <ul className="grid gap-1 tabular-nums">
                        {explainNotes(d.risk_note).map((sentence, i) => (
                          <li key={i}>{sentence}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {/* At the horizon, 7 session hours ahead (D-033). */}
                  <dl className={`grid gap-3 tabular-nums ${fan ? "grid-cols-2" : "grid-cols-2 sm:grid-cols-4"}`}>
                    <Stat label="Price" value={s.price.toFixed(2)} />
                    <Stat
                      label="P(up) in 7 h"
                      value={percent(s.p_up, 0)}
                      hint="chance it ends higher"
                      tone={s.p_up - 0.5}
                    />
                    <Stat
                      label="Median return in 7 h"
                      value={`${s.median_return > 0 ? "+" : ""}${percent(s.median_return, 2)}`}
                      tone={s.median_return}
                    />
                    <Stat label="80% range width" value={percent(s.range_width, 1)} hint="how uncertain" />
                  </dl>
                </div>
              </div>
              {d && (
                <details className="text-sm">
                  <summary className="cursor-pointer text-zinc-500">Details</summary>
                  <div className="mt-3 grid gap-3 text-zinc-600 dark:text-zinc-400">
                    {d.rationale && <p>{d.rationale}</p>}
                    <p className="tabular-nums">
                      Confidence {d.confidence.toFixed(2)} · target {price(d.target)} · invalidation{" "}
                      {price(d.invalidation)} · horizon {d.horizon_hours ?? "–"} h
                    </p>
                    {d.risk_note && (
                      <p className="font-mono text-xs">Risk engine, as written: {d.risk_note}</p>
                    )}
                    {mine.length > 0 && <Orders orders={mine} />}
                  </div>
                </details>
              )}
            </div>
          </details>
        );
      })}
    </div>
  );
}

// tone: its sign colors the value, green up, red down (the value says it too: not by color
// alone).
function Stat({
  label,
  value,
  hint,
  tone = 0,
}: {
  label: string;
  value: string;
  hint?: string;
  tone?: number;
}) {
  return (
    <div>
      <dt className="text-xs text-zinc-500">
        {label}
        {hint && <span className="text-zinc-400 dark:text-zinc-600"> · {hint}</span>}
      </dt>
      <dd className={`text-base font-medium ${toneColor(tone)}`}>{value}</dd>
    </div>
  );
}

function toneColor(tone: number): string {
  return tone > 0
    ? "text-emerald-600 dark:text-emerald-400"
    : tone < 0
      ? "text-red-600 dark:text-red-400"
      : "";
}

// Each position's signed weight (market value / equity: negative for a short), as the
// cycle found the book; null for a cycle that did not record it.
function weights(
  positions: { symbol: string; market_value: number }[] | undefined,
  equity: number | undefined,
): Map<string, number> | null {
  if (!positions || !equity) return null;
  return new Map(positions.map((p) => [p.symbol, p.market_value / equity]));
}

// Whether an order of the symbol filled this cycle, in full or in part.
function traded(orders: CycleDetail["orders"], symbol: string): boolean {
  return orders.some(({ order, fills }) => order.symbol === symbol && fills.length > 0);
}

function weight(signedWeight: number): string {
  return side(signedWeight > 0 ? "long" : signedWeight < 0 ? "short" : "flat", Math.abs(signedWeight));
}

// Each time the LLM called submit_targets: the risk engine's verdict on each target. The
// LLM may submit again after reading a verdict; the last submission is the book.
function Submissions({ submissions }: { submissions: Submission[] }) {
  return (
    <ol className="grid gap-4 text-sm">
      {submissions.map((submission, i) => (
        <li key={i}>
          <p className="mb-1 text-zinc-500">
            Submission {i + 1} of {submissions.length}
            {i === submissions.length - 1 ? ": the book" : ""}
          </p>
          <ul className="grid gap-1 tabular-nums">
            {(submission.verdicts ?? []).map((v) => (
              <li key={v.symbol} className="grid grid-cols-[3.5rem_1fr] gap-x-3">
                <span className="font-medium">{v.symbol}</span>
                <span>
                  {side(v.direction, v.size)}
                  {v.approved_size !== v.size && (
                    <>
                      {" → "}
                      <span className="font-medium">{side(v.direction, v.approved_size)}</span>
                    </>
                  )}
                  {v.notes.length > 0 && (
                    <span className="text-zinc-500"> · {v.notes.join("; ")}</span>
                  )}
                </span>
              </li>
            ))}
          </ul>
        </li>
      ))}
    </ol>
  );
}

function Orders({ orders }: { orders: CycleDetail["orders"] }) {
  if (orders.length === 0) return <Empty>No order.</Empty>;
  return (
    // In a symbol's card: no symbol column. Cells do not wrap; a narrow screen scrolls.
    <div className="overflow-x-auto">
      <table className="w-full whitespace-nowrap text-sm tabular-nums">
        <thead className="text-xs text-zinc-500">
          <tr className="border-b border-zinc-200 dark:border-zinc-800">
            <Th left>Side</Th>
            <Th>Limit</Th>
            <Th>Filled</Th>
            <Th>Average price</Th>
            <th className="pb-2 pl-4 text-left font-normal">Filled at</th>
            <th className="pb-2 pl-4 text-left font-normal">Status</th>
          </tr>
        </thead>
        <tbody>
          {orders.map(({ order, fills }) => {
            const filled = fills.reduce((total, f) => total + f.qty, 0);
            const average =
              filled > 0 ? fills.reduce((total, f) => total + f.qty * Number(f.price), 0) / filled : null;
            // The last fill, as in the order history; ISO times in UTC sort as text.
            const lastFill = fills.map((f) => f.filled_at).sort().at(-1);
            return (
              <tr key={order.client_order_id} className="border-b border-zinc-100 dark:border-zinc-900">
                <td className="py-1.5">
                  {order.side}
                  {/* A trailing stop that filled between cycles, journaled by the cycle that
                      found it filled, not a trade this cycle sent (D-055). */}
                  {isStop(order.client_order_id) && (
                    <span
                      className="ml-1.5 rounded bg-amber-500/15 px-1 text-xs text-amber-700 dark:text-amber-300"
                      title="a trailing stop that filled before this cycle, not an order it sent"
                    >
                      stop
                    </span>
                  )}
                </td>
                <td className="pl-4 text-right">{price(order.limit_price)}</td>
                <td className="pl-4 text-right">
                  {filled} / {order.qty}
                </td>
                <td className="pl-4 text-right">{average === null ? "–" : average.toFixed(2)}</td>
                <td className="pl-4 text-zinc-500">{lastFill ? <LocalTime iso={lastFill} /> : "–"}</td>
                <td className="pl-4 text-zinc-500">{orderStatus(order.status, filled, order.qty)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Th({ children, left = false }: { children: React.ReactNode; left?: boolean }) {
  return <th className={`pb-2 font-normal ${left ? "text-left" : "pl-4 text-right"}`}>{children}</th>;
}

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="text-sm text-zinc-500">{children}</p>;
}

function side(direction: string, size: number): string {
  // 0.05 → "5%", 0.0546 → "5.5%"
  return direction === "flat" ? "flat" : `${direction} ${Number((size * 100).toFixed(1))}%`;
}

function percent(value: number, digits: number): string {
  return `${(value * 100).toFixed(digits)}%`;
}

function signed(value: number): string {
  const rounded = Math.round(value * 100); // no "−0%"
  return `${rounded > 0 ? "+" : rounded < 0 ? "−" : ""}${Math.abs(rounded)}%`;
}

// Decimal prices arrive as text from the API.
function price(value: string | null | undefined): string {
  return value ? Number(value).toFixed(2) : "–";
}

function duration(start: string, end: string): string {
  const seconds = Math.round((Date.parse(end) - Date.parse(start)) / 1000);
  // "42s", "1m30"
  return seconds < 60
    ? `${seconds}s`
    : `${Math.floor(seconds / 60)}m${String(seconds % 60).padStart(2, "0")}`;
}
