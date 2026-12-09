import PositionsTable from "@/components/PositionsTable";
import Section, { Unavailable } from "@/components/Section";
import { getPortfolio } from "@/lib/api";

// The book now: each position with the thesis Kelly holds it for.
export default async function PositionsPage() {
  const portfolio = await getPortfolio();
  return (
    <Section title="Open positions">
      {portfolio.ok ? (
        <PositionsTable positions={portfolio.data.positions} equity={portfolio.data.equity} />
      ) : (
        <Unavailable error={portfolio.error} />
      )}
    </Section>
  );
}
