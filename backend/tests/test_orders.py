from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from alpaca.common.exceptions import APIError
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, OrderStatus, OrderType, TimeInForce
from alpaca.trading.models import Order
from alpaca.trading.requests import (
    LimitOrderRequest,
    MarketOrderRequest,
    TrailingStopOrderRequest,
)

from kelly.execution import PlannedOrder
from kelly.journal import Cycle, load_cycle, make_engine, save_cycle
from kelly.orders import apply_stop, client_order_id, get_resting_stops, send_order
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


BUY = PlannedOrder(symbol="SPY", side="buy", qty=10, opens=True)
FILLED_AT = datetime(2026, 12, 8, 15, 21, tzinfo=UTC)


def http_error(status: int) -> APIError:
    return APIError(
        '{"code":40410000,"message":"order not found"}',
        MagicMock(response=MagicMock(status_code=status)),
    )


def trade(
    status: OrderStatus, filled: str = "0", price: str | None = None
) -> MagicMock:
    return order(
        status,
        kind=OrderType.LIMIT,
        side=OrderSide.BUY,
        filled_qty=filled,
        filled_avg_price=price,
        filled_at=FILLED_AT if price else None,
    )


def new_order_client(*statuses: MagicMock) -> MagicMock:
    """A client with no order under Kelly's id yet, which then reads `statuses`."""
    client = MagicMock(spec=TradingClient)
    client.get_order_by_client_id.side_effect = http_error(404)
    client.submit_order.return_value = trade(OrderStatus.PENDING_NEW)
    client.get_order_by_id.side_effect = list(statuses)
    return client


def test_client_order_id_is_the_same_on_a_retry() -> None:
    assert client_order_id(42, "SPY", 1) == client_order_id(42, "SPY", 1)
    assert client_order_id(42, "SPY", 1) == "kelly-42-SPY-1"


def test_limit_order_is_sent_ioc_and_its_fill_recorded() -> None:
    client = new_order_client(
        trade(OrderStatus.PENDING_NEW), trade(OrderStatus.FILLED, "10", "680.1234")
    )

    sent = send_order(client, BUY, Decimal("680.50"), "kelly-42-SPY-1", no_wait)

    [request] = client.submit_order.call_args.args
    assert isinstance(request, LimitOrderRequest)
    assert request.time_in_force == TimeInForce.IOC
    assert (request.limit_price, request.client_order_id) == (680.5, "kelly-42-SPY-1")
    assert (sent.status, sent.limit_price, sent.alpaca_id) == (
        "filled",
        Decimal("680.50"),
        str(NEW),
    )
    [fill] = sent.fills
    assert (fill.qty, fill.price, fill.filled_at) == (
        10,
        Decimal("680.1234"),
        FILLED_AT,
    )


def test_partial_fill_records_what_filled() -> None:
    # IOC: what could not fill at once is cancelled, the rest stays filled.
    client = new_order_client(trade(OrderStatus.CANCELED, "3", "680.10"))

    sent = send_order(client, BUY, Decimal("680.50"), "kelly-42-SPY-1", no_wait)

    assert sent.status == "canceled"
    assert [f.qty for f in sent.fills] == [3]


def test_order_that_did_not_fill_has_no_fill() -> None:
    client = new_order_client(trade(OrderStatus.CANCELED))

    assert (
        send_order(client, BUY, Decimal("680.50"), "kelly-42-SPY-1", no_wait).fills
        == []
    )


def test_close_without_a_quote_goes_as_a_market_order() -> None:
    client = new_order_client(trade(OrderStatus.FILLED, "10", "680.10"))
    close = PlannedOrder(symbol="SPY", side="sell", qty=10, opens=False)

    sent = send_order(client, close, None, "kelly-42-SPY-0", no_wait)

    [request] = client.submit_order.call_args.args
    assert isinstance(request, MarketOrderRequest)
    assert request.time_in_force == TimeInForce.IOC
    # The journal takes an order with no limit price.
    engine = make_engine("sqlite://")
    cycle_id = save_cycle(
        engine, Cycle(started_at=FILLED_AT, status="done", orders=[sent])
    )
    assert load_cycle(engine, cycle_id).orders[0].limit_price is None


def test_order_already_sent_is_read_back_not_sent_again() -> None:
    # A cycle retried after a crash: Alpaca already has the order under Kelly's id.
    client = MagicMock(spec=TradingClient)
    client.get_order_by_client_id.return_value = trade(OrderStatus.PENDING_NEW)
    client.get_order_by_id.return_value = trade(OrderStatus.FILLED, "10", "680.10")

    sent = send_order(client, BUY, Decimal("680.50"), "kelly-42-SPY-1", no_wait)

    client.submit_order.assert_not_called()
    assert sent.status == "filled"


def test_error_reading_the_id_sends_nothing() -> None:
    # Only "not found" means the order was never sent: any other error stops the cycle.
    client = MagicMock(spec=TradingClient)
    client.get_order_by_client_id.side_effect = http_error(500)

    with pytest.raises(APIError):
        send_order(client, BUY, Decimal("680.50"), "kelly-42-SPY-1", no_wait)
    client.submit_order.assert_not_called()
