"""Which stop order each position needs around a trade (D-021, D-025). No I/O.

Every position has one GTC trailing stop at Alpaca, trailing by its initial stop's
distance. Alpaca holds back the shares an open order covers, so a stop is shrunk or
cancelled *before* a reduction, and placed or grown *after* the trade, on the filled
position.
"""

from typing import Literal

from pydantic import BaseModel


class RestingStop(BaseModel):
    """A trailing stop already at Alpaca."""

    order_id: str
    qty: int  # whole shares, always positive
    side: Literal["buy", "sell"]  # sell protects a long
    trail_percent: float


class StopOrder(BaseModel):
    """What to do with a position's stop. Quantities are whole shares; positions are
    signed (a short is negative)."""

    action: Literal["place", "resize", "cancel"]
    order_id: str | None = None  # the resting stop to resize or cancel
    qty: int = 0  # shares the stop covers after the action
    side: Literal["buy", "sell"] | None = None  # for "place": sell protects a long
    trail_percent: float | None = None  # for "place"


def trail_percent(entry: float, stop: float) -> float:
    """The initial stop's distance from the reviewed price, in percent (2.5 = 2.5%)."""
    return round(abs(stop / entry - 1) * 100, 2)


def before_trade(
    current: int, target: int, stop: RestingStop | None
) -> StopOrder | None:
    """Free the shares a trade needs: cancel the stop on a close or a flip, shrink it on a
    reduction. Nothing to do on an opening or an add."""
    if stop is None:
        return None
    if target == 0 or current * target < 0:
        return StopOrder(action="cancel", order_id=stop.order_id)
    if abs(target) < stop.qty:
        return StopOrder(action="resize", order_id=stop.order_id, qty=abs(target))
    return None


def after_trade(
    position: int,
    stop: RestingStop | None,
    new_trail_percent: float | None,
    cancelled: RestingStop | None = None,
) -> StopOrder | None:
    """Make the stop match the position after the trade. `new_trail_percent` serves a
    position without a stop; `cancelled` puts the old trail back if a close failed."""
    if position == 0:
        return StopOrder(action="cancel", order_id=stop.order_id) if stop else None
    side: Literal["buy", "sell"] = "sell" if position > 0 else "buy"
    if stop is None:
        if cancelled is not None and cancelled.side == side:
            # Trails from the price now: part of a locked-in profit may be given back.
            new_trail_percent = cancelled.trail_percent
        if new_trail_percent is None:
            # A position must never stay without a stop (D-025): stop the cycle.
            raise ValueError(f"position of {position} shares has no stop and no trail")
        return StopOrder(
            action="place",
            qty=abs(position),
            side=side,
            trail_percent=new_trail_percent,
        )
    if stop.qty != abs(position):
        return StopOrder(action="resize", order_id=stop.order_id, qty=abs(position))
    return None
