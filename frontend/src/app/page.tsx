import LineChart from "@/components/LineChart";
import LocalTime from "@/components/LocalTime";
import PositionsTable from "@/components/PositionsTable";
import { getCycles, getPortfolio, type CycleSummary, type Portfolio } from "@/lib/api";

// The overview: Kelly's book now and its last cycles. Each section is filled in by the
// next steps of the plan (step 11); for now they show that the API answers.
export default async function Home() {
  const [portfolio, cycles] = await Promise.all([getPortfolio(), getCycles()]);
  const latest = cycles.ok ? cycles.data[0] : undefined;

  return (
    <div className="grid gap-6 md:grid-cols-2">
      <Section title="Kelly and the market">
        {cycles.ok && portfolio.ok ? (
          <EquityChart cycles={cycles.data} now={portfolio.data} />
        ) : (
          <Unavailable error={cycles.ok ? (portfolio.ok ? "" : portfolio.error) : cycles.error} />
        )}
      </Section>
      <Section title="Exposure">
        {cycles.ok && portfolio.ok ? (
          <ExposureChart cycles={cycles.data} now={portfolio.data} />
        ) : (
          <Unavailable error={cycles.ok ? (portfolio.ok ? "" : portfolio.error) : cycles.error} />
        )}
      </Section>
      <Section title="Open positions" wide>
        {portfolio.ok ? (
          <PositionsTable positions={portfolio.data.positions} equity={portfolio.data.equity} />
        ) : (
          <Unavailable error={portfolio.error} />
        )}
      </Section>
      <Section title="Decision timeline" wide>
        {cycles.ok ? (
          <p>
            {cycles.data.length} cycles
            {latest && (
              <>
                , the last #{latest.id} ({latest.status}) started <LocalTime iso={latest.started_at} />
              </>
            )}
          </p>
        ) : (
          <Unavailable error={cycles.error} />
        )}
      </Section>
    </div>
  );
}

// Oldest first, only cycles that read the account: Kelly's curve is the equity each saw.
function measured(cycles: CycleSummary[]): CycleSummary[] {
  return cycles.filter((c) => c.equity !== null).reverse();
}

// SPY is the market's reference, not a benchmark: it is always 100% long, while Kelly runs
// a long/short book with a capped net exposure (judging the decisions is step 12's job).
// Both indexed to 100 at the first cycle: one axis, never two (equity and SPY's price
// have different scales). Kelly's curve ends at its equity now; SPY's at the last cycle.
function EquityChart({ cycles, now }: { cycles: CycleSummary[]; now: Portfolio }) {
  const points = measured(cycles);
  if (points.length === 0) return <p className="text-sm text-zinc-500">No cycle yet.</p>;
  const equity0 = points[0].equity!;
  const spy0 = points.find((c) => c.spy !== null)?.spy ?? null;
  return (
    <>
    <LineChart
      times={[...points.map((c) => c.started_at), "now"]}
      series={[
        {
          name: "Kelly",
          slot: 1,
          values: [...points.map((c) => (c.equity! / equity0) * 100), (now.equity / equity0) * 100],
        },
        {
          name: "SPY",
          slot: 2,
          values: [...points.map((c) => (c.spy !== null && spy0 ? (c.spy / spy0) * 100 : null)), null],
        },
      ]}
      unit="index"
      caption="Kelly's equity and SPY at each cycle, both indexed to 100 at the first cycle"
    />
    <p className="mt-2 text-xs text-zinc-500">
      SPY is the market, always 100% long. Kelly runs a long/short book with a capped net
      exposure: on an up day SPY should do better, on a down day worse.
    </p>
    </>
  );
}

// The book each cycle found before trading, then the book now, next to the risk engine's
// limits.
function ExposureChart({ cycles, now }: { cycles: CycleSummary[]; now: Portfolio }) {
  const points = measured(cycles);
  if (points.length === 0) return <p className="text-sm text-zinc-500">No cycle yet.</p>;
  const pct = (v: number | null) => (v === null ? null : v * 100);
  const maxGross = now.max_gross;
  const maxNet = now.max_net;
  return (
    <LineChart
      times={[...points.map((c) => c.started_at), "now"]}
      series={[
        { name: "Gross", slot: 1, values: [...points.map((c) => pct(c.gross)), pct(now.gross)] },
        { name: "Net", slot: 2, values: [...points.map((c) => pct(c.net)), pct(now.net)] },
      ]}
      references={[
        { value: maxGross * 100, label: `gross limit ${percent(maxGross)}` },
        { value: maxNet * 100, label: `net limit ±${percent(maxNet)}` },
        { value: -maxNet * 100, label: "" },
      ]}
      unit="percent"
      caption="Gross and net exposure at each cycle, in percent of equity, with the risk engine's limits"
    />
  );
}

function Section({
  title,
  wide = false,
  children,
}: {
  title: string;
  wide?: boolean;
  children: React.ReactNode;
}) {
  return (
    <section
      className={`rounded-lg border border-zinc-200 p-5 dark:border-zinc-800 ${wide ? "md:col-span-2" : ""}`}
    >
      <h2 className="mb-3 text-sm font-medium uppercase tracking-wide text-zinc-500">{title}</h2>
      {children}
    </section>
  );
}

function Unavailable({ error }: { error: string }) {
  return <p className="text-sm text-amber-600">API unavailable ({error})</p>;
}

function percent(value: number): string {
  return `${(value * 100).toFixed(1)}%`;
}
