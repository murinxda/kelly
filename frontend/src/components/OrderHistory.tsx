// Kelly's trades and the stops that filled at Alpaca, newest first, one page of the API at a
// time. A row opens (plain <details>, no JavaScript) to its fills; the pages are links
// (?page=2), so they work without JavaScript too.
import Link from "next/link";
import LocalTime from "@/components/LocalTime";
import type { OrderPage, OrderRow } from "@/lib/api";
import { orderStatus } from "@/lib/orderStatus";

// Decimal prices arrive as text from the API.
function price(value: number | string | null | undefined): string {
  return value == null ? "–" : Number(value).toFixed(2);
}

const COLUMNS =
  "grid-cols-[0.75rem_6.5rem_3.5rem_3rem_1fr] md:grid-cols-[1rem_10rem_4rem_5rem_6rem_6rem_6rem_1fr]";

export default function OrderHistory({ page }: { page: OrderPage }) {
  if (page.total === 0) {
    return <p className="text-sm text-zinc-500">No order yet.</p>;
  }
  return (
    <div className="text-sm">
      <Header />
      {page.orders.length === 0 && (
        <p className="py-2 text-zinc-500">No order on this page.</p>
      )}
      {page.orders.map((order) => (
        <Order key={order.id} order={order} />
      ))}
      <Pages page={page} />
    </div>
  );
}

function Header() {
  return (
    <div
      className={`grid ${COLUMNS} gap-2 border-b border-zinc-200 pb-2 text-xs text-zinc-500 md:gap-3 dark:border-zinc-800`}
    >
      <span />
      <span>When</span>
      <span>Symbol</span>
      <span>Side</span>
      <span className="text-right">Filled</span>
      <span className="hidden text-right md:block">Avg price</span>
      <span className="hidden md:block">Status</span>
      <span className="hidden md:block">Cycle</span>
    </div>
  );
}

// While the orders load: the real header over grey rows the height of real ones (one line
// on a wide screen, two on a phone), so the page does not jump when they arrive.
export function OrderHistorySkeleton() {
  const bar = "h-3 rounded bg-zinc-200 dark:bg-zinc-800";
  return (
    <div className="animate-pulse text-sm" aria-busy="true" aria-label="Loading the orders">
      <Header />
      {Array.from({ length: 6 }, (_, i) => (
        <div
          key={i}
          className={`grid h-[81px] ${COLUMNS} content-center gap-x-2 gap-y-3 border-b border-zinc-100 md:h-[37px] md:gap-x-3 dark:border-zinc-900`}
        >
          <span />
          <span className={`${bar} w-24`} />
          <span className={`${bar} w-10`} />
          <span className={`${bar} w-8`} />
          <span className={`${bar} ml-auto w-10`} />
          <span className={`${bar} ml-auto hidden w-14 md:block`} />
          <span className={`${bar} hidden w-12 md:block`} />
          <span className={`${bar} hidden w-14 md:block`} />
          <span className={`${bar} col-span-full col-start-2 w-40 md:hidden`} />
        </div>
      ))}
    </div>
  );
}

function Order({ order }: { order: OrderRow }) {
  const statusText = orderStatus(order.status, order.filled_qty, order.qty);
  const status = (
    <>
      {statusText}
      {order.filled_qty > 0 && <> · avg {price(order.avg_price)}</>}
    </>
  );
  return (
    <details className="group border-b border-zinc-100 dark:border-zinc-900">
      <summary
        className={`grid cursor-pointer list-none ${COLUMNS} items-baseline gap-x-2 gap-y-1 py-2 tabular-nums md:gap-x-3`}
      >
        {/* Opens to the order's fills. */}
        <span className="text-zinc-400 transition-transform group-open:rotate-90">›</span>
        {/* The last fill; the cycle's start if nothing filled. */}
        <span className="text-zinc-600 dark:text-zinc-400">
          <LocalTime iso={order.filled_at ?? order.cycle_started_at} />
        </span>
        <span className="font-medium">{order.symbol}</span>
        <span>
          {order.side}
          {/* A trailing stop that filled between cycles, not a trade Kelly sent (D-055). */}
          {order.stop && (
            <span className="ml-1.5 rounded bg-amber-500/15 px-1 text-xs text-amber-700 dark:text-amber-300">
              stop
            </span>
          )}
        </span>
        <span className="text-right">
          {order.filled_qty}
          <span className="text-zinc-500">/{order.qty}</span>
        </span>
        <span className="hidden text-right md:block">{price(order.avg_price)}</span>
        <span className="hidden text-zinc-600 md:block dark:text-zinc-400">{statusText}</span>
        <span className="hidden md:block">
          <CycleLink order={order} />
        </span>
        {/* On a phone, the status, price and cycle on a second line. */}
        <span className="col-span-full col-start-2 text-zinc-500 md:hidden">
          {status} · <CycleLink order={order} />
        </span>
      </summary>
      <div className="mb-3 ml-5 text-xs text-zinc-600 tabular-nums md:ml-7 dark:text-zinc-400">
        {order.fills.length === 0 ? (
          <p>No fill: Alpaca filled none of the {order.qty} shares.</p>
        ) : (
          <ul className="grid gap-1">
            {order.fills.map((fill) => (
              <li key={fill.id}>
                <LocalTime iso={fill.filled_at} />: {fill.qty} shares at {price(fill.price)}
              </li>
            ))}
          </ul>
        )}
      </div>
    </details>
  );
}

function CycleLink({ order }: { order: OrderRow }) {
  return (
    <Link
      href={`/cycles/${order.cycle_id}`}
      className="text-sky-700 hover:underline dark:text-sky-400"
      // A stop is journaled by the cycle that found it filled, not one that sent it.
      title={order.stop ? "the cycle that found this stop filled" : "the cycle that sent this order"}
    >
      cycle {order.cycle_id}
    </Link>
  );
}

function Pages({ page }: { page: OrderPage }) {
  // Past the last page (an old link), Newer still leads back.
  if (page.pages <= 1 && page.page <= 1) return null;
  const link = "text-sky-700 hover:underline dark:text-sky-400";
  return (
    <nav aria-label="Order pages" className="mt-3 flex items-center gap-4 text-xs text-zinc-500">
      {page.page > 1 ? (
        <Link href={`/positions?page=${Math.min(page.page - 1, page.pages)}`} className={link}>
          ← Newer
        </Link>
      ) : (
        <span>← Newer</span>
      )}
      <span>
        Page {page.page} of {page.pages}
      </span>
      {page.page < page.pages ? (
        <Link href={`/positions?page=${page.page + 1}`} className={link}>
          Older →
        </Link>
      ) : (
        <span>Older →</span>
      )}
    </nav>
  );
}
