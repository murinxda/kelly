"""Sends the trades (D-016, D-036) and trailing stops (D-021, D-025) to Alpaca.

Every function returns only once Alpaca reports the final state: a pending order blocks
the next one on the same symbol (D-021).
"""

import logging
import time
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from time import monotonic
from typing import Literal
from uuid import UUID

from alpaca.common.exceptions import APIError
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import (
    OrderSide,
    OrderType,
    PositionSide,
    QueryOrderStatus,
    TimeInForce,
)
from alpaca.trading.models import Order, Position
from alpaca.trading.requests import (
    GetOrdersRequest,
    LimitOrderRequest,
    MarketOrderRequest,
    OrderRequest,
    ReplaceOrderRequest,
    TrailingStopOrderRequest,
)

from kelly.data.market_data import Quote
from kelly.execution.planning import PlannedOrder, limit_price
from kelly.journal.models import STOP_PREFIX, Fill, TradeOrder
from kelly.risk.stops import RestingStop, StopOrder, after_trade, before_trade

# A stop waiting for its trigger. Off hours Alpaca shows "accepted" instead of "new".
RESTING = {"new", "accepted"}
GONE = {"canceled", "filled", "expired"}  # a cancelled stop, or one that triggered
WAIT_SECONDS = 60  # paper fills and cancels took up to a minute at the open
log = logging.getLogger(__name__)

# A trade has ended: filled, cancelled (with part of it filled, maybe), or refused.
ENDED = {"filled", "canceled", "expired", "rejected"}


def client_order_id(cycle_id: int, index: int, planned: PlannedOrder) -> str:
    """Deterministic, so a retried cycle finds the order it already sent. Side and
    quantity are in it because a retry plans again: the same place can then hold a
    different order (a flip's opening, once its close filled)."""
    return f"kelly-{cycle_id}-{planned.symbol}-{index}-{planned.side}-{planned.qty}"


def whole_shares(qty: str | float | None) -> int:
    """Alpaca's "10", "10.0" or None, in whole shares (Kelly trades no fractions)."""
    return int(float(qty or 0))


def fills(order: Order) -> list[Fill]:
    """One fill from Alpaca's total and average price: reading each execution would cost
    another call. Its time is the last fill's, else when the order closed (never
    earlier than the fill)."""
    filled = whole_shares(order.filled_qty)
    if not filled:
        return []
    filled_at = order.filled_at or order.updated_at
    if filled_at is None or order.filled_avg_price is None:
        raise RuntimeError(
            f"order {order.id} filled {filled} shares without time or price"
        )
    return [
        Fill(
            filled_at=filled_at, qty=filled, price=Decimal(str(order.filled_avg_price))
        )
    ]


def journal_order(order: Order, client_order_id: str) -> TradeOrder:
    """A filled stop, or an order of Kelly's the journal missed, read back from Alpaca."""
    order_fills = fills(order)
    return TradeOrder(
        client_order_id=client_order_id,
        symbol=str(order.symbol),  # always set on a stock order
        side=OrderSide(order.side).value,
        qty=whole_shares(order.qty) or sum(f.qty for f in order_fills),
        limit_price=Decimal(str(order.limit_price)) if order.limit_price else None,
        alpaca_id=str(order.id),
        status=order.status.value,
        fills=order_fills,
    )


def missed_orders(
    client: TradingClient, cycle_id: int, since: datetime, journaled: set[str]
) -> list[TradeOrder]:
    """This cycle's orders that Alpaca has and the journal does not: sent just before the
    time limit fired. If Alpaca cannot be asked, the journal's answer stands."""
    prefix = f"kelly-{cycle_id}-"
    try:
        orders = client.get_orders(
            GetOrdersRequest(status=QueryOrderStatus.ALL, after=since, limit=500)
        )
    except Exception:
        log.exception("could not ask Alpaca for cycle %s's orders", cycle_id)
        return []
    return [
        journal_order(o, o.client_order_id)
        for o in orders
        if isinstance(o, Order)
        and o.client_order_id
        and o.client_order_id.startswith(prefix)
        and o.client_order_id not in journaled
    ]


def send_order(
    client: TradingClient,
    planned: PlannedOrder,
    limit: Decimal | None,
    client_id: str,
    sleep: Callable[[float], None] = time.sleep,
) -> TradeOrder:
    """Send one trade and wait until it ends (D-016, D-036).

    A DAY limit order, or a DAY market order when `limit` is None: closes and reductions
    (D-057). Still open after WAIT_SECONDS, it is cancelled, keeping what filled. An order
    already at Alpaca with `client_id` was sent before a crash: read
    back, never resent.
    """
    try:
        order = client.get_order_by_client_id(client_id)
    except APIError as error:
        if error.status_code != 404:
            raise
        side = OrderSide(planned.side)
        # DAY, not IOC: Alpaca's paper account fills an order in pieces over a few
        # seconds, and an IOC order would cancel the rest after the first one (D-057).
        if limit is None:
            request: OrderRequest = MarketOrderRequest(
                symbol=planned.symbol,
                qty=planned.qty,
                side=side,
                time_in_force=TimeInForce.DAY,
                client_order_id=client_id,
            )
        else:
            request = LimitOrderRequest(
                symbol=planned.symbol,
                qty=planned.qty,
                side=side,
                time_in_force=TimeInForce.DAY,
                limit_price=float(limit),
                client_order_id=client_id,
            )
        order = client.submit_order(request)
    else:
        # Already sent: it must be this very order, or its fill would be recorded as
        # another's (D-014).
        assert isinstance(order, Order)
        sent = (order.symbol, OrderSide(order.side).value, whole_shares(order.qty))
        if sent != (planned.symbol, planned.side, planned.qty):
            raise RuntimeError(f"order {client_id} at Alpaca is {sent}, not {planned}")
    assert isinstance(order, Order)
    try:
        final = wait_for(client, order.id, ENDED, sleep)
    except TimeoutError:
        # A DAY order still open could fill after the stop is set: cancel it, and keep
        # what filled before (D-057).
        cancel(client, order.id, sleep)
        final = wait_for(client, order.id, GONE, sleep)  # gone: read it once more
    trade = TradeOrder(
        client_order_id=client_id,
        symbol=planned.symbol,
        side=planned.side,
        qty=planned.qty,
        limit_price=limit,
        alpaca_id=str(final.id),
        status=final.status.value,
        fills=fills(final),
    )
    return trade


def get_resting_stops(client: TradingClient) -> dict[str, RestingStop]:
    """Each symbol's resting trailing stop. Two on one symbol means Kelly lost track of
    one: the cycle stops rather than guess."""
    stops: dict[str, RestingStop] = {}
    for order in client.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN)):
        assert isinstance(order, Order)
        if order.type != OrderType.TRAILING_STOP:
            continue
        if order.symbol is None or order.symbol in stops:
            raise RuntimeError(f"more than one trailing stop on {order.symbol}")
        stops[order.symbol] = resting(order)
    return stops


def filled_stops(client: TradingClient, symbols: tuple[str, ...]) -> list[TradeOrder]:
    """The closed trailing stops that filled, fully or partly, for the journal (D-055).

    One request per symbol: Alpaca filters on submission time, and a GTC stop can rest
    for days while other symbols trade. Each trade on a symbol replaces its stop first
    (D-025), so its last 50 closed orders hold it. Closed only: their fills are final."""
    stops = []
    for symbol in symbols:
        request = GetOrdersRequest(
            status=QueryOrderStatus.CLOSED, symbols=[symbol], limit=50
        )
        for order in client.get_orders(request):
            assert isinstance(order, Order)
            if order.type != OrderType.TRAILING_STOP:
                continue
            stop = journal_order(order, f"{STOP_PREFIX}{order.id}")
            if stop.fills:
                stops.append(stop)
    return stops


def apply_stop(
    client: TradingClient,
    symbol: str,
    action: StopOrder,
    current: RestingStop | None,
    sleep: Callable[[float], None] = time.sleep,
) -> RestingStop | None:
    """Do what `stops.py` asked for one symbol and return the stop that rests after it."""
    if action.action == "cancel":
        if action.order_id is None:
            raise ValueError(f"{symbol}: a cancel needs the stop's order id")
        cancel(client, UUID(action.order_id), sleep)
        return None
    if action.action == "resize":
        if action.order_id is None or current is None:
            raise ValueError(f"{symbol}: no resting stop to resize")
        # A replace is a new order with a new id: the old one ends as "replaced".
        order = client.replace_order_by_id(
            action.order_id, ReplaceOrderRequest(qty=action.qty)
        )
    else:
        if action.side is None or action.trail_percent is None:
            raise ValueError(f"{symbol}: a new stop needs a side and a trail")
        order = client.submit_order(
            TrailingStopOrderRequest(
                symbol=symbol,
                qty=action.qty,
                side=OrderSide(action.side),
                time_in_force=TimeInForce.GTC,
                trail_percent=action.trail_percent,
            )
        )
    assert isinstance(order, Order)
    final = wait_for(client, order.id, RESTING | {"rejected"}, sleep)
    if final.status.value == "rejected":
        raise RuntimeError(f"{symbol} stop {action.action} rejected: {final}")
    return resting(final)


def cancel(
    client: TradingClient, order_id: UUID, sleep: Callable[[float], None]
) -> None:
    """Cancel an order and wait until it is gone (filled meanwhile counts as gone)."""
    try:
        client.cancel_order_by_id(order_id)
    except APIError:
        pass  # already filled or cancelled: checked just below
    wait_for(client, order_id, GONE, sleep)


def wait_for(
    client: TradingClient,
    order_id: UUID,
    statuses: set[str],
    sleep: Callable[[float], None],
) -> Order:
    """Poll the order until its status is in `statuses`. Past WAIT_SECONDS the cycle
    stops: nothing is built on an order in an unknown state (D-014)."""
    deadline = monotonic() + WAIT_SECONDS
    while True:
        order = client.get_order_by_id(order_id)
        assert isinstance(order, Order)
        status = order.status.value
        if status in statuses:
            return order
        if monotonic() >= deadline:
            raise TimeoutError(
                f"order {order_id} still {status} after {WAIT_SECONDS} s"
            )
        sleep(1)


def resting(order: Order) -> RestingStop:
    side: Literal["buy", "sell"] = "buy" if order.side == OrderSide.BUY else "sell"
    if order.qty is None or order.trail_percent is None:
        raise RuntimeError(f"stop {order.id} has no quantity or trail")
    return RestingStop(
        order_id=str(order.id),
        qty=whole_shares(order.qty),
        side=side,
        trail_percent=float(order.trail_percent),
    )


def trade_symbol(
    client: TradingClient,
    cycle_id: int,
    symbol: str,
    orders: list[PlannedOrder],
    *,
    current: int,
    stop: RestingStop | None,
    quote: Quote | None,
    trail_percent: float | None,
    trades: list[TradeOrder],
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """One symbol's trades with its stop around them (D-021, D-025). Each trade is added
    to `trades` as soon as it is done, so a later failure still journals it.

    1. Free the shares: cancel the stop on a close or flip, shrink it on a reduction.
       If the position is no longer `current` (a stop triggered while the LLM thought),
       skip the trades: the planned close would open a short.
    2. Send the orders in turn; a partial fill ends them (a flip opens only once its
       close filled).
    3. Read the position back and make the stop match it, also when a trade raised:
       the error is raised again once the position is protected.
    """
    target = current + sum(o.qty if o.side == "buy" else -o.qty for o in orders)
    cancelled = None
    action = before_trade(current, target, stop)
    if action is not None:
        cancelled = stop if action.action == "cancel" else None
        stop = apply_stop(client, symbol, action, stop, sleep)
    held = get_position(client, symbol)
    if held != current:
        log.warning(
            "%s: position is %d shares, not %d (a stop triggered?): trades skipped",
            symbol,
            held,
            current,
        )
        orders = []
    failure: BaseException | None = None
    for index, planned in enumerate(orders):
        # Closes and reductions at market: getting out matters more than the price (D-057).
        limit = None
        if planned.opens and quote is not None:
            limit = limit_price(planned.side, quote)
        try:
            trade = send_order(
                client, planned, limit, client_order_id(cycle_id, index, planned), sleep
            )
        except BaseException as error:  # noqa: BLE001 (raised again below)
            # A refusal, or the time limit (a BaseException, D-038): protect what is held
            # before the cycle stops.
            failure = error
            break
        trades.append(trade)
        if sum(f.qty for f in trade.fills) < planned.qty:
            break
    action = after_trade(get_position(client, symbol), stop, trail_percent, cancelled)
    if action is not None:
        apply_stop(client, symbol, action, stop, sleep)
    if failure is not None:
        raise failure


def get_position(client: TradingClient, symbol: str) -> int:
    """The symbol's signed position at Alpaca, in shares (a short is negative)."""
    try:
        position = client.get_open_position(symbol)
    except APIError as error:
        if error.status_code != 404:
            raise
        return 0  # no position: Alpaca answers "not found"
    assert isinstance(position, Position)
    shares = abs(whole_shares(position.qty))
    return -shares if position.side == PositionSide.SHORT else shares
