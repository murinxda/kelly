"""Execution: from the risk engine's verdict to orders (D-016, D-021).

Plain functions with no I/O for now: the shares each verdict asks for, and the orders that
take the current position there. Sending them comes in the next steps.
"""

import math
from collections.abc import Collection, Mapping
from typing import Literal

from pydantic import BaseModel

from kelly.market_data import Quote
from kelly.risk import MIN_TRADE, Verdict, signed

# How far the live price may have moved since the decision, as a share of the symbol's
# 80% forecast range, before an opening is skipped (D-032).
MAX_MOVE = 0.25


class PlannedOrder(BaseModel):
    """One order to send. Quantities are whole shares (D-021)."""

    symbol: str
    side: Literal["buy", "sell"]
    qty: int  # always positive
    # Whether it opens or grows a position. Orders that reduce or close go first and must
    # have filled before an opening on the other side (a flip) is sent (D-021).
    opens: bool


def target_shares(verdict: Verdict, equity: float, price: float) -> int:
    """The signed whole shares a verdict asks for. Rounded toward zero, so a position is
    never bigger than the risk engine approved."""
    return math.trunc(signed(verdict) * equity / price)


def plan_orders(
    verdicts: list[Verdict],
    *,
    equity: float,
    prices: Mapping[str, float],
    current: Mapping[str, int],
    borrowable: Collection[str],
) -> tuple[list[PlannedOrder], list[str]]:
    """The orders that take each position from `current` (signed shares) to its verdict,
    reductions first, and a note for every target not followed.

    - A flip is two orders, a close then an open: Alpaca refuses one order that crosses
      zero (D-021).
    - A short is opened or grown only on an easy-to-borrow symbol (`borrowable`).
    - A change worth less than MIN_TRADE of equity is skipped, unless it closes: share
      rounding and price moves must not send a small order every cycle (D-026).
    """
    reductions: list[PlannedOrder] = []
    openings: list[PlannedOrder] = []
    notes: list[str] = []
    for v in verdicts:
        price = prices[v.symbol]
        now = current.get(v.symbol, 0)
        target = target_shares(v, equity, price)
        if target < min(now, 0) and v.symbol not in borrowable:
            notes.append(f"{v.symbol}: not easy to borrow, no short opened or grown")
            target = min(now, 0)  # keep a short held, close a long
        if target != 0 and abs(target - now) * price < MIN_TRADE * equity:
            continue
        if now * target < 0:  # a flip: close, then open
            reductions.append(order(v.symbol, -now, opens=False))
            openings.append(order(v.symbol, target, opens=True))
        elif abs(target) < abs(now):
            reductions.append(order(v.symbol, target - now, opens=False))
        elif target != now:
            openings.append(order(v.symbol, target - now, opens=True))
    return reductions + openings, notes


def order(symbol: str, shares: int, opens: bool) -> PlannedOrder:
    """An order for a signed number of shares: positive buys, negative sells."""
    side: Literal["buy", "sell"] = "buy" if shares > 0 else "sell"
    return PlannedOrder(symbol=symbol, side=side, qty=abs(shares), opens=opens)


def check_prices(
    orders: list[PlannedOrder],
    *,
    decided: Mapping[str, float],
    quotes: Mapping[str, Quote],
    range_width: Mapping[str, float],
) -> tuple[list[PlannedOrder], list[str]]:
    """Skip an opening whose price moved too far since the decision (D-032).

    The decision read a price (`decided`) a few minutes to 20 minutes old; orders go out
    at the live quote. If the price has moved by more than MAX_MOVE of the symbol's 80%
    forecast range, either way, the forecast the agent judged no longer describes the
    trade: the opening waits for the next cycle. Reductions and closes always go: they
    lower the risk, whatever the price. An opening with no usable quote is skipped too.
    """
    kept: list[PlannedOrder] = []
    notes: list[str] = []
    for o in orders:
        if not o.opens:
            kept.append(o)
            continue
        quote = quotes.get(o.symbol)
        if quote is None or quote.bid <= 0 or quote.ask <= 0:
            notes.append(f"{o.symbol}: no usable live quote, opening skipped")
            continue
        live = (quote.bid + quote.ask) / 2
        move = live / decided[o.symbol] - 1
        limit = MAX_MOVE * range_width[o.symbol]
        if abs(move) > limit:
            notes.append(
                f"{o.symbol}: price moved {move:+.2%} since the decision, beyond"
                f" {limit:.2%} ({MAX_MOVE} of its forecast range), opening skipped"
            )
            continue
        kept.append(o)
    return kept, notes
