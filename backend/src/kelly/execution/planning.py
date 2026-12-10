"""Execution: from the risk engine's verdict to orders (D-016, D-021).

Plain functions with no I/O for now: the shares each verdict asks for, and the orders that
take the current position there. Sending them comes in the next steps.
"""

import math
from collections.abc import Collection, Mapping
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Literal

from pydantic import BaseModel

from kelly.data.market_data import Quote
from kelly.risk.engine import MIN_TRADE, Verdict, signed

# How far the live price may have moved since the decision, as a share of the symbol's
# 80% forecast range, before an opening is skipped (D-032).
MAX_MOVE = 0.25
# How far past the quote an IOC limit order may fill: half the bid-ask spread, and at
# least this share of the price (D-034).
MIN_BUFFER = 0.0005
CENT = Decimal("0.01")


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


def limit_price(side: Literal["buy", "sell"], quote: Quote) -> Decimal | None:
    """The limit of an IOC order: past the live quote by a small buffer (D-034).

    A buy may pay up to the ask plus the buffer, a sell receive down to the bid minus it.
    Alpaca fills at the best price across exchanges (NBBO), so the limit is a cap, not the
    price paid; what cannot fill at once is cancelled, never chased (D-016). The buffer is
    half the spread, so it scales with each symbol's liquidity, with a floor of MIN_BUFFER
    of the price for a one-cent spread. Rounded to the cent, away from the quote.

    None when IEX shows no bid or no ask: only a close gets here then (an opening is
    skipped, D-032), and it goes as a market order, since it lowers the risk.
    """
    if quote.bid <= 0 or quote.ask <= 0:
        return None
    # In Decimal: quotes are exact cents, and in floats 100.05 + 0.05 is
    # 100.10000000000001, which would round up to 100.11.
    bid, ask = Decimal(str(quote.bid)), Decimal(str(quote.ask))
    mid = (bid + ask) / 2
    # Prices of $1 and more take cents at Alpaca; every symbol Kelly trades is far above.
    if mid < 1:
        raise ValueError(f"{quote.symbol} at {mid}: sub-dollar prices need 4 decimals")
    buffer = max((ask - bid) / 2, Decimal(str(MIN_BUFFER)) * mid)
    if side == "buy":
        return (ask + buffer).quantize(CENT, rounding=ROUND_CEILING)
    return (bid - buffer).quantize(CENT, rounding=ROUND_FLOOR)
