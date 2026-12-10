"""Exposure-adjusted return: Kelly against SPY held at Kelly's own net exposure.

Kelly's return alone says little: a book 30% net long in a rising market gains without
any skill. So between two cycles that traded, the benchmark holds SPY at the net exposure
Kelly held just after the first one's trades: the positions it found, plus what its
orders filled (longs positive, shorts negative). Not what the risk engine approved: an
opening skipped or an order partly filled leaves the book short of it. The gap between
the two returns is what Kelly's picks and sides added on top of the market, at the risk
it took.

Per segment, from the journal alone (no data fetched):
- Kelly: equity at the next cycle over equity at this one, minus 1 (fees, slippage and
  stops included);
- benchmark: the net exposure times SPY's return between the two cycles' live prices;
- SPY: SPY's return, for reference (held at 100%).
Returns compound over the segments. Run: `uv run python -m kelly.benchmark`.
"""

from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise

from sqlalchemy import Engine
from sqlalchemy.orm import selectinload
from sqlmodel import Session, col, select

from kelly.journal import Cycle, TradeOrder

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
    for order in cycle.orders:
        sign = 1.0 if order.side == "buy" else -1.0
        value += sum(sign * f.qty * float(f.price) for f in order.fills)
    return value / equity


@dataclass
class Segment:
    start: datetime
    exposure: float
    kelly: float  # Kelly's return over the segment
    benchmark: float  # SPY's return times the exposure
    spy: float  # SPY's return


def segments(cycles: list[Cycle]) -> list[Segment]:
    """One segment per pair of consecutive traded cycles (oldest first), skipping a pair
    with no equity, no SPY price or no book recorded."""
    result = []
    for this, after in pairwise(cycles):
        equity, next_equity = this.inputs.get("equity"), after.inputs.get("equity")
        spy = this.inputs.get("signals", {}).get("SPY", {}).get("price")
        next_spy = after.inputs.get("signals", {}).get("SPY", {}).get("price")
        exposure = net_exposure(this)
        if not (equity and next_equity and spy and next_spy) or exposure is None:
            continue
        spy_return = next_spy / spy - 1
        result.append(
            Segment(
                start=this.started_at,
                exposure=exposure,
                kelly=next_equity / equity - 1,
                benchmark=exposure * spy_return,
                spy=spy_return,
            )
        )
    return result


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
    from kelly.journal import make_engine
    from kelly.settings import Settings

    found = segments(traded_cycles(make_engine(Settings().database_url)))
    if not found:
        raise SystemExit(
            "Fewer than two traded cycles in the journal: nothing to compare."
        )
    print("start (UTC)       exposure   Kelly  benchmark     SPY")
    for s in found:
        print(
            f"{s.start:%Y-%m-%d %H:%M}  {s.exposure:+8.1%} {s.kelly:+7.2%}"
            f" {s.benchmark:+10.2%} {s.spy:+7.2%}"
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
