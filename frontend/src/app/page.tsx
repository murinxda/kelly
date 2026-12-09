import { getCycles, getPortfolio } from "@/lib/api";

// The overview: Kelly's book now and its last cycles. Each section is filled in by the
// next steps of the plan (step 11); for now they show that the API answers.
export default async function Home() {
  const [portfolio, cycles] = await Promise.all([getPortfolio(), getCycles()]);
  const latest = cycles.ok ? cycles.data[0] : undefined;

  return (
    <div className="grid gap-6 md:grid-cols-2">
      <Section title="Equity and exposure">
        {portfolio.ok ? (
          <p>
            Equity {portfolio.data.equity.toLocaleString("en-US", { style: "currency", currency: "USD" })},
            gross {percent(portfolio.data.gross)} of {percent(portfolio.data.max_gross)},
            net {percent(portfolio.data.net)} of ±{percent(portfolio.data.max_net)}
          </p>
        ) : (
          <Unavailable error={portfolio.error} />
        )}
      </Section>
      <Section title="Open positions">
        {portfolio.ok ? (
          <p>{portfolio.data.positions.length} open</p>
        ) : (
          <Unavailable error={portfolio.error} />
        )}
      </Section>
      <Section title="Decision timeline" wide>
        {cycles.ok ? (
          <p>
            {cycles.data.length} cycles
            {latest && `, the last #${latest.id} (${latest.status}) started ${latest.started_at}`}
          </p>
        ) : (
          <Unavailable error={cycles.error} />
        )}
      </Section>
    </div>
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
