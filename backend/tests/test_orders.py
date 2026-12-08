from typing import Any
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from alpaca.common.exceptions import APIError
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, OrderStatus, OrderType, TimeInForce
from alpaca.trading.models import Order
from alpaca.trading.requests import TrailingStopOrderRequest

from kelly.orders import apply_stop, get_resting_stops
from kelly.stops import RestingStop, StopOrder

OLD = UUID(int=1)
NEW = UUID(int=2)


def order(
    status: OrderStatus,
    order_id: UUID = NEW,
    symbol: str = "SPY",
    kind: OrderType = OrderType.TRAILING_STOP,
    **fields: Any,
) -> MagicMock:
    values = {"side": OrderSide.SELL, "qty": "10", "trail_percent": "3.0"} | fields
    return MagicMock(
        spec=Order, id=order_id, symbol=symbol, type=kind, status=status, **values
    )


def no_wait(seconds: float) -> None:
    pass


STOP = RestingStop(order_id=str(OLD), qty=10, side="sell", trail_percent=3.0)


def test_resting_stops_by_symbol() -> None:
    client = MagicMock(spec=TradingClient)
    client.get_orders.return_value = [
        order(OrderStatus.NEW, OLD),
        order(OrderStatus.NEW, NEW, symbol="QQQ", kind=OrderType.LIMIT),
    ]

    assert get_resting_stops(client) == {"SPY": STOP}


def test_two_stops_on_one_symbol_fail() -> None:
    client = MagicMock(spec=TradingClient)
    client.get_orders.return_value = [
        order(OrderStatus.NEW, OLD),
        order(OrderStatus.NEW, NEW),
    ]

    with pytest.raises(AssertionError, match="more than one trailing stop on SPY"):
        get_resting_stops(client)


def test_place_waits_until_the_stop_rests() -> None:
    client = MagicMock(spec=TradingClient)
    client.submit_order.return_value = order(OrderStatus.PENDING_NEW)
    pending, rested = order(OrderStatus.PENDING_NEW), order(OrderStatus.NEW)
    client.get_order_by_id.side_effect = [pending, rested]
    sleeps: list[float] = []
    action = StopOrder(action="place", qty=10, side="sell", trail_percent=3.0)

    stop = apply_stop(client, "SPY", action, None, sleeps.append)

    assert stop == RestingStop(
        order_id=str(NEW), qty=10, side="sell", trail_percent=3.0
    )
    assert sleeps == [1]  # read once more after "pending_new"
    [request] = client.submit_order.call_args.args
    assert isinstance(request, TrailingStopOrderRequest)
    assert request.time_in_force == TimeInForce.GTC
    assert (request.qty, request.side, request.trail_percent) == (10, "sell", 3.0)


def test_resize_returns_the_new_order_id() -> None:
    # A replace is a new order: the stop to manage next has the new id.
    client = MagicMock(spec=TradingClient)
    client.replace_order_by_id.return_value = order(OrderStatus.PENDING_NEW, qty="4")
    client.get_order_by_id.return_value = order(OrderStatus.NEW, qty="4")
    action = StopOrder(action="resize", order_id=str(OLD), qty=4)

    stop = apply_stop(client, "SPY", action, STOP, no_wait)

    assert stop is not None and (stop.order_id, stop.qty) == (str(NEW), 4)
    assert client.replace_order_by_id.call_args.args[1].qty == 4


def test_cancel_waits_until_the_stop_is_gone() -> None:
    client = MagicMock(spec=TradingClient)
    client.get_order_by_id.side_effect = [
        order(OrderStatus.PENDING_CANCEL, OLD),
        order(OrderStatus.CANCELED, OLD),
    ]
    action = StopOrder(action="cancel", order_id=str(OLD))

    assert apply_stop(client, "SPY", action, STOP, no_wait) is None
    client.cancel_order_by_id.assert_called_once_with(OLD)


def test_cancel_of_a_stop_that_just_triggered() -> None:
    # Alpaca refuses to cancel a filled order: the stop is gone all the same.
    client = MagicMock(spec=TradingClient)
    client.cancel_order_by_id.side_effect = APIError(
        '{"code":42210000,"message":"order is already in \\"filled\\" state"}'
    )
    client.get_order_by_id.return_value = order(OrderStatus.FILLED, OLD)
    action = StopOrder(action="cancel", order_id=str(OLD))

    assert apply_stop(client, "SPY", action, STOP, no_wait) is None


def test_rejected_stop_stops_the_cycle() -> None:
    client = MagicMock(spec=TradingClient)
    client.submit_order.return_value = order(OrderStatus.PENDING_NEW)
    client.get_order_by_id.return_value = order(OrderStatus.REJECTED)
    action = StopOrder(action="place", qty=10, side="sell", trail_percent=3.0)

    with pytest.raises(RuntimeError, match="SPY stop place rejected"):
        apply_stop(client, "SPY", action, None, no_wait)


def test_order_stuck_pending_times_out_on_the_clock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Each read takes 2 s and each wait 1 s: the 60 s pass after 21 reads, not 60.
    now = [0.0]
    monkeypatch.setattr("kelly.orders.monotonic", lambda: now[0])

    def slow_read(order_id: UUID) -> MagicMock:
        now[0] += 2
        return order(OrderStatus.PENDING_CANCEL, OLD)

    def wait(seconds: float) -> None:
        now[0] += seconds

    client = MagicMock(spec=TradingClient)
    client.get_order_by_id.side_effect = slow_read
    action = StopOrder(action="cancel", order_id=str(OLD))

    with pytest.raises(TimeoutError, match="still pending_cancel after 60 s"):
        apply_stop(client, "SPY", action, STOP, wait)
    assert client.get_order_by_id.call_count == 21
    assert now[0] == 62
