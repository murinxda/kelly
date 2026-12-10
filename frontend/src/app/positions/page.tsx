import { Suspense } from "react";
import AutoRefresh from "@/components/AutoRefresh";
import OrderHistory, { OrderHistorySkeleton } from "@/components/OrderHistory";
import PositionsTable from "@/components/PositionsTable";
import Section, { Unavailable } from "@/components/Section";
import { getOrders, getPortfolio } from "@/lib/api";

// The book now: each position with the thesis Kelly holds it for; below, the orders that
// made it, a page at a time (?page=2).
export default async function PositionsPage({ searchParams }: PageProps<"/positions">) {
  const portfolio = await getPortfolio();
  return (
    <div className="grid gap-6">
      <div className="-mb-4">
        <AutoRefresh />
      </div>
      <Section title="Open positions">
        {portfolio.ok ? (
          <PositionsTable positions={portfolio.data.positions} equity={portfolio.data.equity} />
        ) : (
          <Unavailable error={portfolio.error} />
        )}
      </Section>
      <Section title="Order history">
        {/* The page number is only known when the page is asked for. */}
        <Suspense fallback={<OrderHistorySkeleton />}>
          <Orders searchParams={searchParams} />
        </Suspense>
      </Section>
    </div>
  );
}

async function Orders({ searchParams }: Pick<PageProps<"/positions">, "searchParams">) {
  const asked = Number((await searchParams).page);
  // Anything but a whole number from 1 is the first page.
  const orders = await getOrders(Number.isInteger(asked) && asked >= 1 ? asked : 1);
  return orders.ok ? <OrderHistory page={orders.data} /> : <Unavailable error={orders.error} />;
}
