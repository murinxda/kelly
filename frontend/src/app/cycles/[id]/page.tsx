// One cycle in full: what Kelly saw (Timestral's signals, its book), what the LLM proposed
// and what the risk engine made of each submission, and the orders that followed.
import Link from "next/link";
import { notFound } from "next/navigation";
import { Suspense } from "react";
import Conversation from "@/components/Conversation";
import { Change, STATUS } from "@/components/DecisionTimeline";
import FanChart, { FanLegend, type ForecastRecord } from "@/components/FanChart";
import LocalTime from "@/components/LocalTime";
import Section, { Unavailable } from "@/components/Section";
import { getCycle, type CycleDetail } from "@/lib/api";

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
  const { cycle, decisions, orders } = result.data;
  const inputs = cycle.inputs as {
    signals?: Record<string, Signal>;
    forecasts?: Record<string, ForecastRecord>; // kept since D-046
    equity?: number;
    market_open?: boolean;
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
        <h2 className="text-xl font-semibold">Cycle {cycle.id}</h2>
        <p className="flex flex-wrap gap-x-3 text-sm text-zinc-500">
          <LocalTime iso={cycle.started_at} />
          <span>{STATUS[cycle.status] ?? cycle.status}</span>
          {cycle.finished_at && <span>{duration(cycle.started_at, cycle.finished_at)}</span>}
          {inputs.market_open !== undefined && (
            <span>market {inputs.market_open ? "open" : "closed"}</span>
          )}
          {inputs.equity !== undefined && (
            <span className="tabular-nums">
              equity {inputs.equity.toLocaleString("en-US", { style: "currency", currency: "USD" })}
            </span>
          )}
        </p>
        {cycle.error && <p className="text-sm text-amber-600">{cycle.error}</p>}
      </header>

      <Section title="What Timestral saw">
        {inputs.signals ? <Signals signals={inputs.signals} /> : <Empty>No forecast.</Empty>}
      </Section>

      <Section title="Timestral's forecasts">
        {inputs.forecasts ? (
          <Fans forecasts={inputs.forecasts} decisions={decisions} />
        ) : (
          <Empty>Not kept: this cycle ran before the journal kept the forecasts (D-046).</Empty>
        )}
      </Section>

      {/* The whole loop, for the cycles that kept it; it holds the prompt and the
          submissions, shown apart below for the older cycles. */}
      {transcript && (
        <Section title="The agent's loop">
          <Conversation prompt={cycle.prompt} transcript={transcript} />
        </Section>
      )}

      <Section title="What Kelly decided">
        <Decisions decisions={decisions} />
      </Section>

      {/* One submission is the book above; more show how the LLM answered the verdicts. */}
      {!transcript && submissions.length > 1 && (
        <Section title="Submissions to the risk engine">
          <Submissions submissions={submissions} />
        </Section>
      )}

      <Section title="Orders">
        <Orders orders={orders} />
      </Section>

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

function Signals({ signals }: { signals: Record<string, Signal> }) {
  return (
    <table className="w-full text-sm tabular-nums">
      <thead className="text-xs text-zinc-500">
        <tr className="border-b border-zinc-200 dark:border-zinc-800">
          <Th left>Symbol</Th>
          <Th>Price</Th>
          {/* At the horizon, 7 session hours ahead (D-033). */}
          <Th>P(up)</Th>
          <Th>Median return</Th>
          <Th>80% range width</Th>
        </tr>
      </thead>
      <tbody>
        {Object.entries(signals).map(([symbol, s]) => (
          <tr key={symbol} className="border-b border-zinc-100 dark:border-zinc-900">
            <td className="py-1.5 font-medium">{symbol}</td>
            <td className="text-right">{s.price.toFixed(2)}</td>
            <td className="text-right">{s.p_up.toFixed(2)}</td>
            <td className="text-right">{percent(s.median_return, 2)}</td>
            <td className="text-right">{percent(s.range_width, 1)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

// One fan per symbol, the ones Kelly holds or takes first. Each has its own price scale.
function Fans({
  forecasts,
  decisions,
}: {
  forecasts: Record<string, ForecastRecord>;
  decisions: CycleDetail["decisions"];
}) {
  const positioned = new Map(
    decisions
      .filter((d) => (d.approved_direction ?? d.direction) !== "flat")
      .map((d) => [d.symbol, d]),
  );
  const symbols = Object.keys(forecasts).sort(
    (a, b) => Number(positioned.has(b)) - Number(positioned.has(a)),
  );
  return (
    <div className="grid gap-4">
      <FanLegend />
      <div className="grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
        {symbols.map((symbol) => {
          const d = positioned.get(symbol);
          return (
            <FanChart
              key={symbol}
              symbol={d ? `${symbol} · ${d.approved_direction ?? d.direction}` : symbol}
              record={forecasts[symbol]}
              target={d?.target ? Number(d.target) : null}
              invalidation={d?.invalidation ? Number(d.invalidation) : null}
            />
          );
        })}
      </div>
    </div>
  );
}

function Decisions({ decisions }: { decisions: CycleDetail["decisions"] }) {
  const active = decisions.filter(
    (d) => d.direction !== "flat" || (d.approved_direction ?? "flat") !== "flat",
  );
  const flat = decisions.filter((d) => !active.includes(d)).map((d) => d.symbol);
  if (decisions.length === 0) return <Empty>No decision.</Empty>;
  return (
    <div className="grid gap-4 text-sm">
      {active.map((d) => (
        <div key={d.symbol} className="grid gap-1">
          <ul>
            <Change d={d} />
          </ul>
          <div className="ml-[4.25rem] grid gap-1 text-zinc-600 dark:text-zinc-400">
            {d.thesis && <p className="text-zinc-900 dark:text-zinc-100">{d.thesis}</p>}
            <p>{d.rationale}</p>
            <p className="text-xs tabular-nums">
              Confidence {d.confidence.toFixed(2)} · target {price(d.target)} · invalidation{" "}
              {price(d.invalidation)} · horizon {d.horizon_hours ?? "–"} h
            </p>
          </div>
        </div>
      ))}
      {flat.length > 0 && <p className="text-zinc-500">flat: {flat.join(", ")}</p>}
    </div>
  );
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
    <table className="w-full text-sm tabular-nums">
      <thead className="text-xs text-zinc-500">
        <tr className="border-b border-zinc-200 dark:border-zinc-800">
          <Th left>Symbol</Th>
          <Th left>Side</Th>
          <Th>Limit</Th>
          <Th>Filled</Th>
          <Th>Average price</Th>
          <Th left>Status</Th>
        </tr>
      </thead>
      <tbody>
        {orders.map(({ order, fills }) => {
          const filled = fills.reduce((total, f) => total + f.qty, 0);
          const average =
            filled > 0 ? fills.reduce((total, f) => total + f.qty * Number(f.price), 0) / filled : null;
          return (
            <tr key={order.client_order_id} className="border-b border-zinc-100 dark:border-zinc-900">
              <td className="py-1.5 font-medium">{order.symbol}</td>
              <td>{order.side}</td>
              <td className="text-right">{price(order.limit_price)}</td>
              <td className="text-right">
                {filled} / {order.qty}
              </td>
              <td className="text-right">{average === null ? "–" : average.toFixed(2)}</td>
              {/* IOC orders: the part not filled at once is canceled, as Alpaca reports. */}
              <td className="pl-4 text-zinc-500">{order.status}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function Th({ children, left = false }: { children: React.ReactNode; left?: boolean }) {
  return <th className={`pb-2 font-normal ${left ? "text-left" : "text-right"}`}>{children}</th>;
}

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="text-sm text-zinc-500">{children}</p>;
}

function side(direction: string, size: number): string {
  return direction === "flat" ? "flat" : `${direction} ${(size * 100).toFixed(1)}%`;
}

function percent(value: number, digits: number): string {
  return `${(value * 100).toFixed(digits)}%`;
}

// Decimal prices arrive as text from the API.
function price(value: string | null | undefined): string {
  return value ? Number(value).toFixed(2) : "–";
}

function duration(start: string, end: string): string {
  const seconds = Math.round((Date.parse(end) - Date.parse(start)) / 1000);
  return seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
}
