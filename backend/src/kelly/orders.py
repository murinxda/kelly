"""Orders at Alpaca: the trades (D-016, D-036) and the trailing stops (D-021, D-025).

`execution.py` plans the trades and `stops.py` decides what each position's stop needs;
this module sends them and waits for Alpaca to confirm. On paper, a placement, a cancel or a replace takes a moment, and the
next order on the symbol is refused while the previous one is pending (D-021): every
function here returns only once Alpaca reports the final state.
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

from kelly.execution import PlannedOrder, limit_price
from kelly.journal import STOP_PREFIX, Fill, TradeOrder
from kelly.market_data import Quote
from kelly.stops import RestingStop, StopOrder, after_trade, before_trade

# A stop waiting for its trigger. Off hours Alpaca shows "accepted" instead of "new".
RESTING = {"new", "accepted"}
GONE = {"canceled", "filled", "expired"}  # a cancelled stop, or one that triggered
WAIT_SECONDS = 60  # paper fills and cancels took up to a minute at the open
log = logging.getLogger(__name__)

# An IOC trade has ended: filled, or cancelled for what could not fill at once (with part
# of it filled, maybe), or refused.
ENDED = {"filled", "canceled", "expired", "rejected"}


def client_order_id(cycle_id: int, index: int, planned: PlannedOrder) -> str:
    """The id Kelly gives an order: the same cycle, place among the symbol's orders, side
    and quantity always give the same id, so a retried cycle finds the order it already
    sent. The side and quantity are in it because a retry plans again from the position
    then: the order at the same place can be a different one (a flip's opening, once its
    close has filled), which must be sent, not mistaken for the old one."""
    return f"kelly-{cycle_id}-{planned.symbol}-{index}-{planned.side}-{planned.qty}"


def missed_orders(
    client: TradingClient, cycle_id: int, since: datetime, journaled: set[str]
) -> list[TradeOrder]:
    """The orders of this cycle (ids starting `kelly-<cycle_id>-`) that Alpaca has and the
    journal does not: one sent just before the time limit fired, while Kelly waited for
    its fill. Each comes as it stands now, with one fill from Alpaca's total and average
    price, like a trade's. If Alpaca cannot be asked, none: the journal's answer stands."""
    prefix = f"kelly-{cycle_id}-"
    try:
        orders = client.get_orders(
            GetOrdersRequest(status=QueryOrderStatus.ALL, after=since, limit=500)
        )
    except Exception:
        log.exception("could not ask Alpaca for cycle %s's orders", cycle_id)
        return []
    missed = []
    for order in orders:
        if not isinstance(order, Order) or order.client_order_id in journaled:
            continue
        if not (order.client_order_id or "").startswith(prefix):
            continue
        filled = int(float(order.filled_qty or 0))
        missed.append(
            TradeOrder(
                client_order_id=order.client_order_id,
                symbol=str(order.symbol),  # always set on a stock order
                side=OrderSide(order.side).value,
                qty=int(float(order.qty or 0)),
                limit_price=(
                    Decimal(str(order.limit_price)) if order.limit_price else None
                ),
                alpaca_id=str(order.id),
                status=order.status.value,
                fills=[],
            )
        )
        if filled:
            filled_at = order.filled_at or order.updated_at
            assert filled_at is not None and order.filled_avg_price is not None
            missed[-1].fills = [
                Fill(
                    filled_at=filled_at,
                    qty=filled,
                    price=Decimal(str(order.filled_avg_price)),
                )
            ]
    return missed


def send_order(
    client: TradingClient,
    planned: PlannedOrder,
    limit: Decimal | None,
    client_id: str,
    sleep: Callable[[float], None] = time.sleep,
) -> TradeOrder:
    """Send one trade, wait until it ends and return it for the journal (D-036).

    An IOC limit order (D-016), or an IOC market order when `limit` is None: a close with
    no usable quote (D-034). If an order with `client_id` is already at Alpaca, a cycle
    retried after a crash sent it: it is read back, never sent twice. A rejected order is
    returned like any other: the position read back afterwards says what happened.
    """
    try:
        order = client.get_order_by_client_id(client_id)
    except APIError as error:
        if error.status_code != 404:
            raise
        side = OrderSide(planned.side)
        tif = TimeInForce.IOC
        if limit is None:
            request: OrderRequest = MarketOrderRequest(
                symbol=planned.symbol,
                qty=planned.qty,
                side=side,
                time_in_force=tif,
                client_order_id=client_id,
            )
        else:
            request = LimitOrderRequest(
                symbol=planned.symbol,
                qty=planned.qty,
                side=side,
                time_in_force=tif,
                limit_price=float(limit),
                client_order_id=client_id,
            )
        order = client.submit_order(request)
    else:
        # Already sent: it must be this very order, or its fill would be recorded as
        # another's (D-014).
        assert isinstance(order, Order)
        sent = (order.symbol, OrderSide(order.side).value, int(float(order.qty or 0)))
        if sent != (planned.symbol, planned.side, planned.qty):
            raise RuntimeError(f"order {client_id} at Alpaca is {sent}, not {planned}")
    assert isinstance(order, Order)
    final = wait_for(client, order.id, ENDED, sleep)
    trade = TradeOrder(
        client_order_id=client_id,
        symbol=planned.symbol,
        side=planned.side,
        qty=planned.qty,
        limit_price=limit,
        alpaca_id=str(final.id),
        status=final.status.value,
        # An empty list, not left unset: once saved, an unset list cannot be loaded.
        fills=[],
    )
    filled = int(float(final.filled_qty or 0))
    if filled:
        # One fill per order, from Alpaca's total and average price: an IOC order rarely
        # fills in several parts, and the separate executions would cost another call.
        assert final.filled_at is not None and final.filled_avg_price is not None
        trade.fills = [
            Fill(
                filled_at=final.filled_at,
                qty=filled,
                price=Decimal(str(final.filled_avg_price)),
            )
        ]
    return trade


def get_resting_stops(client: TradingClient) -> dict[str, RestingStop]:
    """Each symbol's trailing stop resting at Alpaca. Two on one symbol would mean Kelly
    lost track of one: the cycle stops rather than guess which protects the position."""
    stops: dict[str, RestingStop] = {}
    for order in client.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN)):
        assert isinstance(order, Order)
        if order.type != OrderType.TRAILING_STOP:
            continue
        assert order.symbol is not None and order.symbol not in stops, (
            f"more than one trailing stop on {order.symbol}"
        )
        stops[order.symbol] = resting(order)
    return stops


def filled_stops(client: TradingClient, symbols: tuple[str, ...]) -> list[TradeOrder]:
    """The trailing stops that filled at Alpaca, in full or in part, as orders for the
    journal (D-055), each with one fill (Alpaca's total and average price, like a trade's).

    One request per symbol, not one for all: Alpaca filters orders on when they were
    submitted, not when they filled, and a GTC stop can rest for days while the other
    symbols trade. On its own symbol a stop is the latest order: each trade there cancels
    or replaces it first (D-025), so the last 50 closed orders hold it. The caller keeps
    the ones it has not journaled yet.

    Closed orders only: what they filled is final, so a stop journaled once never needs
    updating. A stop that filled in part and was then cancelled or replaced (a cycle
    closing or resizing the position meanwhile) counts for the shares it sold."""
    stops = []
    for symbol in symbols:
        request = GetOrdersRequest(
            status=QueryOrderStatus.CLOSED, symbols=[symbol], limit=50
        )
        for order in client.get_orders(request):
            assert isinstance(order, Order)
            if order.type != OrderType.TRAILING_STOP:
                continue
            filled = int(float(order.filled_qty or 0))
            if not filled:
                continue
            # The time of its last fill; failing that, when it closed (cancelled after a
            # part filled): later than the fill, never earlier.
            filled_at = order.filled_at or order.updated_at
            assert filled_at is not None and order.filled_avg_price is not None
            stops.append(
                TradeOrder(
                    client_order_id=f"{STOP_PREFIX}{order.id}",
                    symbol=symbol,
                    side=OrderSide(order.side).value,
                    qty=int(float(order.qty or filled)),
                    alpaca_id=str(order.id),
                    status=order.status.value,
                    fills=[
                        Fill(
                            filled_at=filled_at,
                            qty=filled,
                            price=Decimal(str(order.filled_avg_price)),
                        )
                    ],
                )
            )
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
        assert action.order_id is not None
        cancel(client, UUID(action.order_id), sleep)
        return None
    if action.action == "resize":
        assert action.order_id is not None and current is not None
        # A replace is a new order with a new id: the old one ends as "replaced".
        order = client.replace_order_by_id(
            action.order_id, ReplaceOrderRequest(qty=action.qty)
        )
    else:
        assert action.side is not None and action.trail_percent is not None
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
    """Cancel an order and wait until it is gone. One that filled meanwhile (a stop that
    triggered) is gone too: Alpaca then refuses the cancel, which is fine."""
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
    """Read the order once a second until its status is one of `statuses`. Past
    WAIT_SECONDS the cycle stops: an order in an unknown state must not be built on
    (D-014). The deadline is measured on the clock, not counted in reads: each read also
    takes the time of a request."""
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
    assert order.qty is not None and order.trail_percent is not None
    return RestingStop(
        order_id=str(order.id),
        qty=int(float(order.qty)),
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
    """One symbol's trades with its stop around them (D-021, D-025), each added to
    `trades` (the cycle's) as soon as it is done: if a later order raises, the ones that
    went out are still journaled, and the cycle counts as having sent orders.

    `orders` are the symbol's planned orders, reductions first; `current` its signed
    position and `stop` its resting stop before them; `trail_percent` the verdict's, for a
    position that has no stop yet.

    1. Free the shares the trades need: cancel the stop on a close or a flip, shrink it on
       a reduction. Then check the position is still `current`: a stop that triggered
       since the positions were read (during the LLM's minute or two, or the cancel
       itself) has changed it, and the planned close would open a short. The trades are
       skipped; the next cycle decides afresh.
    2. Send the orders in turn. One that does not fill in full ends the symbol's trades: a
       flip's opening goes only once its close has filled (D-021).
    3. Read the position back from Alpaca (an IOC order can fill partly) and make the stop
       match it. A close that failed gets its cancelled stop back at once, also when it
       raised (Alpaca refused it outright, the cycle's time limit, Ctrl-C): the error is
       raised again once the stop is back.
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
        limit = limit_price(planned.side, quote) if quote is not None else None
        try:
            trade = send_order(
                client, planned, limit, client_order_id(cycle_id, index, planned), sleep
            )
        except BaseException as error:  # noqa: BLE001 (raised again below)
            # Alpaca refused the order outright (insufficient qty, wash trade...), or the
            # cycle's time limit fired (a BaseException, D-038): the stop is put back on
            # what is held before the cycle stops (D-014, D-025).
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
    shares = abs(int(float(position.qty)))
    return -shares if position.side == PositionSide.SHORT else shares
