"""Exposure-adjusted return: Kelly against SPY held at Kelly's own net exposure.

Kelly's return alone says little: a book 30% net long in a rising market gains without
any skill. So between two cycles that traded, the benchmark holds SPY at the net exposure
Kelly held just after the first one's trades: the positions it found, plus what its
orders filled (longs positive, shorts negative). Not what the risk engine approved: an
opening skipped or an order partly filled leaves the book short of it. The gap between
the two returns is what Kelly's picks and sides added on top of the market, at the risk
it took.

Per segment:
- Kelly: equity at the next cycle over equity at this one, minus 1 (fees, slippage and
  stops included);
- benchmark: SPY's return between the two cycles' live prices, held at Kelly's net
  exposure. A trailing stop that filled in between changes that exposure at its time
  (D-055): the segment is cut there, the exposure counted again from the shares left at
  the prices then (the closes of the hourly bar the fill fell in), and the benchmark
  compounds SPY's return over each piece;
- SPY: SPY's return, for reference (held at 100%).
Returns compound over the segments. Everything comes from the journal but the closes
at the stops. Run: `uv run python -m kelly.evaluation.benchmark`.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise

import pandas as pd
from sqlalchemy import Engine
from sqlalchemy.orm import selectinload
from sqlmodel import Session, col, select

from kelly.journal import Cycle, TradeOrder, is_stop

# The closes of some symbols' bars, indexed by (symbol, bar start in UTC): Alpaca's in
# the API, a fake in tests.
Closes = Callable[[tuple[str, ...], pd.DatetimeIndex], pd.Series]

TRADED = ("done", "failed_after_orders")  # dry runs change nothing on the account


def net_exposure(cycle: Cycle) -> float | None:
    """Kelly's net exposure just after the cycle's trades, as a fraction of its equity:
    the market value of the positions it found (signed: negative for a short), plus each
    fill at its price (a buy adds, a sell takes away). None when the cycle did not record
    its book."""
    equity = cycle.inputs.get("equity")
    positions = cycle.inputs.get("positions")
    if not equity or positions is None:
        return None
    value = sum(p["market_value"] for p in positions)
    # A stop the cycle journaled filled before it read the book: already out of it.
    for order in (o for o in cycle.orders if not is_stop(o)):
        value += sum(signed(order, f.qty, float(f.price)) for f in order.fills)
    return value / equity


def signed(order: TradeOrder, qty: int, price: float) -> float:
    """What a fill adds to the net exposure in dollars: a buy adds, a sell takes away."""
    return qty * price if order.side == "buy" else -qty * price


def held_shares(cycle: Cycle) -> dict[str, float]:
    """The shares of each position the cycle found, negative for a short (the sign of its
    market value, whatever the sign of Alpaca's qty)."""
    return {
        p["symbol"]: abs(p["qty"]) if p["market_value"] > 0 else -abs(p["qty"])
        for p in cycle.inputs.get("positions") or []
    }


def book(cycle: Cycle) -> dict[str, float]:
    """The shares Kelly held just after the cycle's trades: those it found, plus what its
    own orders filled (a buy adds, a sell takes away). The stops it journaled filled
    before it read the book: already out of it."""
    shares = held_shares(cycle)
    for order in (o for o in cycle.orders if not is_stop(o)):
        sign = 1 if order.side == "buy" else -1
        filled = sum(f.qty for f in order.fills)
        shares[order.symbol] = shares.get(order.symbol, 0.0) + sign * filled
    return shares


def book_read_at(cycle: Cycle) -> datetime:
    """When the cycle read the positions; its start for a cycle that did not record it
    (before D-055)."""
    read = cycle.inputs.get("book_read_at")
    return datetime.fromisoformat(read) if read else cycle.started_at


@dataclass
class StopFill:
    filled_at: datetime
    symbol: str
    shares: int  # positive for a buy (a short bought back), negative for a sell
    price: float


def stop_fills(stops: Iterable[TradeOrder]) -> list[StopFill]:
    """Every fill of the journaled stops, oldest first."""
    found = [
        StopFill(
            f.filled_at,
            o.symbol,
            f.qty if o.side == "buy" else -f.qty,
            float(f.price),
        )
        for o in stops
        for f in o.fills
    ]
    return sorted(found, key=lambda s: s.filled_at)


def bar_start(time: datetime) -> pd.Timestamp:
    """The start of the hourly bar a time falls in (bars start on the hour, in UTC)."""
    return pd.Timestamp(time).tz_convert("UTC").floor("h")


def live_prices(cycle: Cycle) -> dict[str, float]:
    """Each symbol's live price as the cycle read it."""
    signals = cycle.inputs.get("signals", {})
    return {s: v["price"] for s, v in signals.items() if v.get("price")}


@dataclass
class Segment:
    start: datetime
    exposure: float
    kelly: float  # Kelly's return over the segment
    benchmark: float  # SPY's return at the exposure, cut at each stop
    spy: float  # SPY's return
    stops: int = 0  # stop fills in the segment


def segments(
    cycles: list[Cycle],
    stops: Iterable[TradeOrder] = (),
    closes: Closes | None = None,
) -> list[Segment]:
    """One segment per pair of consecutive traded cycles (oldest first), skipping a pair
    with no equity, no SPY price or no book recorded.

    Kelly holds net_exposure(this) from the time `this` read the book until the first
    stop that filled before the next one read it. From each stop on, the exposure is
    counted again in shares: the book after the cycle's trades, less the shares each stop
    sold (or plus those it bought back), each at its price then, over the equity then
    (the cash, moved by the stops' fills, plus those shares). A price "then" is the close
    of the hourly bar the stop filled in, from `closes`; if that bar has not closed, the
    next cycle's live price, failing that this one's.
    """
    fills = stop_fills(stops)
    result = []
    for this, after in pairwise(cycles):
        equity, next_equity = this.inputs.get("equity"), after.inputs.get("equity")
        spy = this.inputs.get("signals", {}).get("SPY", {}).get("price")
        next_spy = after.inputs.get("signals", {}).get("SPY", {}).get("price")
        exposure = net_exposure(this)
        if not (equity and next_equity and spy and next_spy) or exposure is None:
            continue
        start, end = book_read_at(this), book_read_at(after)
        inside = [f for f in fills if start < f.filled_at <= end]
        # Piece by piece: the exposure held times SPY's return until the next stop.
        held, price, growth = exposure, spy, 1.0
        if inside:
            shares = book(this)
            cash = equity * (1 - exposure)  # what the positions after the trades leave
            symbols = {"SPY", *shares, *(f.symbol for f in inside)}
            then = closes_at(closes, symbols, {bar_start(f.filled_at) for f in inside})
            fallback = live_prices(this) | live_prices(after)
            for fill in inside:
                bar = bar_start(fill.filled_at)
                prices = fallback | {s: p for (s, b), p in then.items() if b == bar}
                growth *= 1 + held * (prices["SPY"] / price - 1)
                shares[fill.symbol] = shares.get(fill.symbol, 0.0) + fill.shares
                cash -= fill.shares * fill.price
                # Every symbol Kelly holds is in its universe, whose prices each cycle
                # records: none is left out in practice.
                value = sum(
                    q * prices[s] for s, q in shares.items() if q and s in prices
                )
                if cash + value > 0:
                    held = value / (cash + value)
                price = prices["SPY"]
        growth *= 1 + held * (next_spy / price - 1)
        result.append(
            Segment(
                start=this.started_at,
                exposure=exposure,
                kelly=next_equity / equity - 1,
                benchmark=growth - 1,
                spy=next_spy / spy - 1,
                stops=len(inside),
            )
        )
    return result


def closes_at(
    closes: Closes | None, symbols: set[str], bars: set[pd.Timestamp]
) -> dict[tuple[str, pd.Timestamp], float]:
    """The closes of these symbols' bars, keyed by (symbol, bar start): those known."""
    if closes is None:
        return {}
    wanted = sorted(symbols)
    found = closes(tuple(wanted), pd.DatetimeIndex(sorted(bars)))
    return {
        (s, b): float(found[(s, b)])
        for s in wanted
        for b in bars
        if (s, b) in found.index
    }


def compound(returns: list[float]) -> float:
    total = 1.0
    for r in returns:
        total *= 1 + r
    return total - 1


def traded_cycles(engine: Engine) -> list[Cycle]:
    """Every cycle whose decisions went to the account, oldest first, its orders and
    their fills loaded."""
    with Session(engine) as session:
        cycles = session.exec(
            select(Cycle)
            .where(col(Cycle.status).in_(TRADED))
            .order_by(col(Cycle.started_at))
            .options(
                selectinload(Cycle.orders).selectinload(TradeOrder.fills)  # type: ignore[arg-type]
            )
        ).all()
    return list(cycles)


if __name__ == "__main__":
    from kelly.data.market_data import get_hourly_bars, make_data_client
    from kelly.journal import make_engine, stop_orders
    from kelly.settings import get_settings

    settings = get_settings()
    engine = make_engine(settings.database_url)
    data = make_data_client(settings)

    def alpaca_closes(symbols: tuple[str, ...], bars: pd.DatetimeIndex) -> pd.Series:
        return get_hourly_bars(data, symbols, bars)["close"]

    found = segments(traded_cycles(engine), stop_orders(engine), alpaca_closes)
    if not found:
        raise SystemExit(
            "Fewer than two traded cycles in the journal: nothing to compare."
        )
    print("start (UTC)       exposure   Kelly  benchmark     SPY  stops")
    for s in found:
        print(
            f"{s.start:%Y-%m-%d %H:%M}  {s.exposure:+8.1%} {s.kelly:+7.2%}"
            f" {s.benchmark:+10.2%} {s.spy:+7.2%}  {s.stops:5}"
        )
    kelly = compound([s.kelly for s in found])
    benchmark = compound([s.benchmark for s in found])
    mean_exposure = sum(s.exposure for s in found) / len(found)
    print(
        f"\n{len(found)} segments, mean net exposure {mean_exposure:+.1%}\n"
        f"Kelly {kelly:+.2%}, SPY at Kelly's exposure {benchmark:+.2%}, "
        f"SPY held {compound([s.spy for s in found]):+.2%}\n"
        f"Added by Kelly's picks and sides: {kelly - benchmark:+.2%} "
        "(a few days of returns are mostly noise)"
    )
