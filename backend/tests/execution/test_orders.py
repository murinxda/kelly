from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from alpaca.common.exceptions import APIError
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import (
    OrderSide,
    OrderStatus,
    OrderType,
    PositionSide,
    TimeInForce,
)
from alpaca.trading.models import Order, Position
from alpaca.trading.requests import (
    LimitOrderRequest,
    MarketOrderRequest,
    TrailingStopOrderRequest,
)
from sqlalchemy import Engine

from kelly.cycle import CycleTimeout
from kelly.data.market_data import Quote
from kelly.execution.orders import (
    apply_stop,
    client_order_id,
    filled_stops,
    get_resting_stops,
    missed_orders,
    send_order,
    trade_symbol,
)
from kelly.execution.planning import PlannedOrder
from kelly.journal.models import Cycle, TradeOrder
from kelly.journal.queries import load_cycle, save_cycle
from kelly.risk.stops import RestingStop, StopOrder

OLD = UUID(int=1)
NEW = UUID(int=2)


def order(
    status: OrderStatus,
    order_id: UUID = NEW,
    symbol: str = "SPY",
    kind: OrderType = OrderType.TRAILING_STOP,
    **fields: Any,
) -> MagicMock:
    values = {
        "side": OrderSide.SELL,
        "qty": "10",
        "trail_percent": "3.0",
        "limit_price": None,
    } | fields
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


def test_filled_stops_read_each_symbol_and_keep_the_filled_stops() -> None:
    filled_at = datetime(2026, 12, 9, 15, 10, tzinfo=UTC)
    stop = order(
        OrderStatus.FILLED,
        OLD,
        filled_qty="10",
        filled_avg_price="99.5",
        filled_at=filled_at,
    )
    by_symbol = {
        "SPY": [
            stop,
            # A stop cancelled before a close, nothing filled.
            order(OrderStatus.CANCELED, NEW, filled_qty="0"),
            order(OrderStatus.FILLED, NEW, kind=OrderType.LIMIT),  # Kelly's trade
        ],
        "QQQ": [],
    }
    client = MagicMock(spec=TradingClient)
    client.get_orders.side_effect = lambda request: by_symbol[request.symbols[0]]

    [found] = filled_stops(client, ("SPY", "QQQ"))

    requests = [c.args[0] for c in client.get_orders.call_args_list]
    assert [(r.symbols, r.status.value) for r in requests] == [
        (["SPY"], "closed"),
        (["QQQ"], "closed"),
    ]
    assert (found.client_order_id, found.symbol, found.side, found.qty) == (
        f"stop-{OLD}",
        "SPY",
        "sell",
        10,
    )
    assert found.alpaca_id == str(OLD) and found.status == "filled"
    [fill] = found.fills
    assert (fill.filled_at, fill.qty, fill.price) == (filled_at, 10, Decimal("99.5"))


def test_a_stop_cancelled_after_a_partial_fill_counts_for_what_it_sold() -> None:
    # It sold 4 of its 10 shares, then a cycle cancelled it before closing the rest.
    # Alpaca gave no fill time: when it closed stands in, later than the fill.
    cancelled_at = datetime(2026, 12, 9, 15, 20, tzinfo=UTC)
    client = MagicMock(spec=TradingClient)
    client.get_orders.return_value = [
        order(
            OrderStatus.CANCELED,
            OLD,
            filled_qty="4",
            filled_avg_price="99.5",
            filled_at=None,
            updated_at=cancelled_at,
        )
    ]

    [found] = filled_stops(client, ("SPY",))

    assert (found.qty, found.status) == (10, "canceled")
    [fill] = found.fills
    assert (fill.filled_at, fill.qty, fill.price) == (cancelled_at, 4, Decimal("99.5"))


def test_two_stops_on_one_symbol_fail() -> None:
    client = MagicMock(spec=TradingClient)
    client.get_orders.return_value = [
        order(OrderStatus.NEW, OLD),
        order(OrderStatus.NEW, NEW),
    ]

    with pytest.raises(RuntimeError, match="more than one trailing stop on SPY"):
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
    monkeypatch.setattr("kelly.execution.orders.monotonic", lambda: now[0])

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
    status: OrderStatus,
    filled: str = "0",
    price: str | None = None,
    side: OrderSide = OrderSide.BUY,
) -> MagicMock:
    return order(
        status,
        kind=OrderType.LIMIT,
        side=side,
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
    assert client_order_id(42, 1, BUY) == client_order_id(42, 1, BUY)
    assert client_order_id(42, 1, BUY) == "kelly-42-SPY-1-buy-10"
    # A retry after a flip's close filled plans only the opening, now at place 0.
    close = PlannedOrder(symbol="SPY", side="sell", qty=10, opens=False)
    assert client_order_id(42, 0, BUY) != client_order_id(42, 0, close)


def test_limit_order_is_sent_day_and_its_fill_recorded() -> None:
    client = new_order_client(
        trade(OrderStatus.PENDING_NEW), trade(OrderStatus.FILLED, "10", "680.1234")
    )

    sent = send_order(client, BUY, Decimal("680.50"), "kelly-42-SPY-1", no_wait)

    [request] = client.submit_order.call_args.args
    assert isinstance(request, LimitOrderRequest)
    # DAY: Alpaca fills in pieces over a few seconds, IOC would cancel after the first.
    assert request.time_in_force == TimeInForce.DAY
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


def test_order_cancelled_by_alpaca_records_what_filled() -> None:
    # Alpaca cancelled the rest itself; the cancel after the wait is tested further down.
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


CLOSE = PlannedOrder(symbol="SPY", side="sell", qty=10, opens=False)


def test_market_order_is_sent_day(engine: Engine) -> None:
    client = new_order_client(trade(OrderStatus.FILLED, "10", "680.10"))

    sent = send_order(client, CLOSE, None, "kelly-42-SPY-0", no_wait)

    [request] = client.submit_order.call_args.args
    assert isinstance(request, MarketOrderRequest)
    # DAY: what Alpaca's first fill leaves fills next, where IOC would cancel it.
    assert request.time_in_force == TimeInForce.DAY
    # The journal takes an order with no limit price.
    cycle_id = save_cycle(
        engine, Cycle(started_at=FILLED_AT, status="done", orders=[sent])
    )
    assert load_cycle(engine, cycle_id).orders[0].limit_price is None


def test_market_order_waits_for_the_rest_of_its_fill() -> None:
    client = new_order_client(
        trade(OrderStatus.PARTIALLY_FILLED, "4", "680.10", SELL),
        trade(OrderStatus.FILLED, "10", "680.05", SELL),
    )

    sent = send_order(client, CLOSE, None, "kelly-42-SPY-0", no_wait)

    assert (sent.status, [f.qty for f in sent.fills]) == ("filled", [10])


@pytest.mark.parametrize(
    ("planned", "limit"), [(CLOSE, None), (BUY, Decimal("680.50"))]
)
def test_order_still_open_is_cancelled_keeping_its_fill(
    monkeypatch: pytest.MonkeyPatch, planned: PlannedOrder, limit: Decimal | None
) -> None:
    # A DAY order left open would fill after the stop is set, under no stop.
    now = [0.0]
    monkeypatch.setattr("kelly.execution.orders.monotonic", lambda: now[0])
    client = new_order_client()

    def read(order_id: UUID) -> MagicMock:
        side = OrderSide(planned.side)
        if client.cancel_order_by_id.called:
            return trade(OrderStatus.CANCELED, "4", "680.10", side)
        return trade(OrderStatus.PARTIALLY_FILLED, "4", "680.10", side)

    def wait(seconds: float) -> None:
        now[0] += seconds

    client.get_order_by_id.side_effect = read

    sent = send_order(client, planned, limit, "kelly-42-SPY-0", wait)

    client.cancel_order_by_id.assert_called_once()
    assert (sent.status, [f.qty for f in sent.fills]) == ("canceled", [4])


def test_order_already_sent_is_read_back_not_sent_again() -> None:
    # A cycle retried after a crash: Alpaca already has the order under Kelly's id.
    client = MagicMock(spec=TradingClient)
    client.get_order_by_client_id.return_value = trade(OrderStatus.PENDING_NEW)
    client.get_order_by_id.return_value = trade(OrderStatus.FILLED, "10", "680.10")

    sent = send_order(client, BUY, Decimal("680.50"), "kelly-42-SPY-1", no_wait)

    client.submit_order.assert_not_called()
    assert sent.status == "filled"


def test_order_read_back_that_is_not_the_planned_one_fails() -> None:
    # Never record another order's fill as this one's (D-014).
    client = MagicMock(spec=TradingClient)
    client.get_order_by_client_id.return_value = trade(OrderStatus.FILLED, side=SELL)

    with pytest.raises(RuntimeError, match="kelly-42-SPY-1 at Alpaca is"):
        send_order(client, BUY, Decimal("680.50"), "kelly-42-SPY-1", no_wait)
    client.submit_order.assert_not_called()


def test_error_reading_the_id_sends_nothing() -> None:
    # Only "not found" means the order was never sent: any other error stops the cycle.
    client = MagicMock(spec=TradingClient)
    client.get_order_by_client_id.side_effect = http_error(500)

    with pytest.raises(APIError):
        send_order(client, BUY, Decimal("680.50"), "kelly-42-SPY-1", no_wait)
    client.submit_order.assert_not_called()


QUOTE = Quote(symbol="SPY", bid=100.00, ask=100.20, timestamp=FILLED_AT)
SELL = OrderSide.SELL


def position(shares: int) -> MagicMock:
    side = PositionSide.SHORT if shares < 0 else PositionSide.LONG
    return MagicMock(spec=Position, qty=str(shares), side=side)


def stop_order(status: OrderStatus, qty: int, side: OrderSide = SELL) -> MagicMock:
    return order(status, qty=str(qty), side=side, trail_percent="2.5")


def planned(side: str, qty: int, opens: bool) -> PlannedOrder:
    return PlannedOrder(symbol="SPY", side=side, qty=qty, opens=opens)


def trading(
    client: MagicMock,
    current: int,
    stop: RestingStop | None,
    *orders: PlannedOrder,
    trail: float | None = 2.5,
) -> list[str]:
    """Run trade_symbol and return what was sent to Alpaca, in order."""
    trade_symbol(
        client,
        42,
        "SPY",
        list(orders),
        current=current,
        stop=stop,
        quote=QUOTE,
        trail_percent=trail,
        trades=[],
        sleep=no_wait,
    )
    sent = []
    for name, args, _ in client.mock_calls:
        if name == "submit_order":
            request = args[0]
            kind = "stop" if isinstance(request, TrailingStopOrderRequest) else "trade"
            sent.append(f"{kind} {request.side.value} {request.qty:g}")
        elif name == "replace_order_by_id":
            sent.append(f"resize stop {args[1].qty}")
        elif name == "cancel_order_by_id":
            sent.append("cancel stop")
    return sent


def test_opening_gets_its_stop_after_the_fill() -> None:
    client = new_order_client(
        trade(OrderStatus.FILLED, "100", "100.10"), stop_order(OrderStatus.NEW, 100)
    )
    client.submit_order.side_effect = [
        trade(OrderStatus.PENDING_NEW),
        stop_order(OrderStatus.PENDING_NEW, 100),
    ]
    client.get_open_position.side_effect = [position(0), position(100)]

    sent = trading(client, 0, None, planned("buy", 100, True))

    assert sent == ["trade buy 100", "stop sell 100"]
    assert client.submit_order.call_args.args[0].trail_percent == 2.5


def test_reduction_shrinks_the_stop_first() -> None:
    # Alpaca holds back the shares a stop covers: 100 under the stop, 40 to sell.
    client = new_order_client(
        stop_order(OrderStatus.NEW, 60), trade(OrderStatus.FILLED, "40", "100.00", SELL)
    )
    client.replace_order_by_id.return_value = stop_order(OrderStatus.PENDING_NEW, 60)
    client.submit_order.return_value = trade(OrderStatus.PENDING_NEW)
    client.get_open_position.side_effect = [position(100), position(60)]
    held = STOP.model_copy(update={"qty": 100})

    sent = trading(client, 100, held, planned("sell", 40, False))

    assert sent == ["resize stop 60", "trade sell 40"]  # the stop already fits the 60


def test_flip_cancels_the_stop_then_closes_then_opens() -> None:
    client = new_order_client(
        order(OrderStatus.CANCELED, OLD),
        trade(OrderStatus.FILLED, "10", "100.00", SELL),
        trade(OrderStatus.FILLED, "50", "100.00", SELL),
        stop_order(OrderStatus.NEW, 50, OrderSide.BUY),
    )
    client.submit_order.return_value = trade(OrderStatus.PENDING_NEW)
    client.get_open_position.side_effect = [position(10), position(-50)]

    sent = trading(
        client, 10, STOP, planned("sell", 10, False), planned("sell", 50, True)
    )

    assert sent == ["cancel stop", "trade sell 10", "trade sell 50", "stop buy 50"]
    # The close at market, the opening at a limit (D-057).
    kinds = [
        (type(c.args[0]), c.args[0].time_in_force)
        for c in client.submit_order.call_args_list[:2]
    ]
    assert kinds == [
        (MarketOrderRequest, TimeInForce.DAY),
        (LimitOrderRequest, TimeInForce.DAY),
    ]
    ids = [c.args[0].client_order_id for c in client.submit_order.call_args_list[:2]]
    assert ids == ["kelly-42-SPY-0-sell-10", "kelly-42-SPY-1-sell-50"]


def test_failed_close_puts_the_stop_back_and_opens_nothing() -> None:
    # The flip's close did not fill: the long is still there, so is its old trail.
    client = new_order_client(
        order(OrderStatus.CANCELED, OLD),
        trade(OrderStatus.CANCELED, side=SELL),
        stop_order(OrderStatus.NEW, 10),
    )
    client.submit_order.return_value = trade(OrderStatus.PENDING_NEW)
    client.get_open_position.return_value = position(10)  # before and after

    sent = trading(
        client,
        10,
        STOP,
        planned("sell", 10, False),
        planned("sell", 50, True),
        trail=4.0,
    )

    assert sent == ["cancel stop", "trade sell 10", "stop sell 10"]
    assert client.submit_order.call_args.args[0].trail_percent == STOP.trail_percent


def test_full_close_leaves_no_stop() -> None:
    client = new_order_client(
        order(OrderStatus.CANCELED, OLD),
        trade(OrderStatus.FILLED, "10", "100.00", SELL),
    )
    client.submit_order.return_value = trade(OrderStatus.PENDING_NEW)
    client.get_open_position.side_effect = [position(10), http_error(404)]

    assert trading(client, 10, STOP, planned("sell", 10, False)) == [
        "cancel stop",
        "trade sell 10",
    ]


def test_stop_that_triggered_since_the_decision_skips_the_close() -> None:
    # The stop sold the 10 shares while the LLM was deciding: selling 10 more would
    # open a short with no stop. The cancel finds the stop filled; nothing is sent.
    client = MagicMock(spec=TradingClient)
    client.cancel_order_by_id.side_effect = http_error(422)
    client.get_order_by_id.return_value = order(OrderStatus.FILLED, OLD)
    client.get_open_position.side_effect = http_error(404)

    assert trading(client, 10, STOP, planned("sell", 10, False)) == ["cancel stop"]


def test_close_refused_outright_puts_the_stop_back_then_fails() -> None:
    # Alpaca refuses most orders with an error, not a "rejected" status: the position
    # must not be left without its stop when the cycle stops.
    client = new_order_client(
        order(OrderStatus.CANCELED, OLD), stop_order(OrderStatus.NEW, 10)
    )
    client.submit_order.side_effect = [
        http_error(403),
        stop_order(OrderStatus.PENDING_NEW, 10),
    ]
    client.get_open_position.return_value = position(10)  # before and after

    with pytest.raises(APIError):
        trading(client, 10, STOP, planned("sell", 10, False))
    stop = client.submit_order.call_args.args[0]
    assert isinstance(stop, TrailingStopOrderRequest)
    assert (stop.side, stop.qty, stop.trail_percent) == ("sell", 10, STOP.trail_percent)


def test_a_filled_close_stays_journaled_when_the_opening_is_refused() -> None:
    # A flip: the close fills, then Alpaca refuses the short outright. The close went
    # out: it must be in the cycle's trades, or the cycle would count as having sent
    # nothing (and be run again, D-056).
    client = new_order_client(
        order(OrderStatus.CANCELED, OLD),
        trade(OrderStatus.FILLED, "10", "100.00", SELL),
    )
    client.submit_order.side_effect = [trade(OrderStatus.PENDING_NEW), http_error(403)]
    client.get_open_position.side_effect = [position(10), http_error(404)]
    trades: list[TradeOrder] = []

    with pytest.raises(APIError):
        trade_symbol(
            client,
            42,
            "SPY",
            [planned("sell", 10, False), planned("sell", 50, True)],
            current=10,
            stop=STOP,
            quote=QUOTE,
            trail_percent=2.5,
            trades=trades,
            sleep=no_wait,
        )
    assert [(t.side, t.qty) for t in trades] == [("sell", 10)]


def test_time_limit_during_a_close_puts_the_stop_back_then_fails() -> None:
    # The cycle's alarm fires while the close waits (D-038): after the 15:20 cycle, a
    # missing stop would stay missing until 10:20 the next day.
    client = new_order_client(
        order(OrderStatus.CANCELED, OLD), stop_order(OrderStatus.NEW, 10)
    )
    client.get_order_by_client_id.side_effect = CycleTimeout("over the time limit")
    client.submit_order.return_value = stop_order(OrderStatus.PENDING_NEW, 10)
    client.get_open_position.return_value = position(10)  # before and after

    with pytest.raises(CycleTimeout):
        trading(client, 10, STOP, planned("sell", 10, False))
    stop = client.submit_order.call_args.args[0]
    assert isinstance(stop, TrailingStopOrderRequest)
    assert (stop.side, stop.qty, stop.trail_percent) == ("sell", 10, STOP.trail_percent)


SINCE = datetime(2026, 12, 8, 15, 20, tzinfo=UTC)


def test_missed_orders_are_the_cycles_orders_the_journal_lacks() -> None:
    # Cycle 4's QQQ sell is at Alpaca, filled, though the journal missed it (the time
    # limit fired while Kelly waited for its fill). Its SPY buy is journaled already;
    # cycle 41's id must not pass for cycle 4's.
    def market(cid: str, **fields: Any) -> MagicMock:
        return order(
            OrderStatus.FILLED, kind=OrderType.MARKET, client_order_id=cid, **fields
        )

    client = MagicMock(spec=TradingClient)
    client.get_orders.return_value = [
        market("kelly-41-SPY-0-buy-10"),
        market("kelly-4-SPY-0-buy-10"),
        market(
            "kelly-4-QQQ-0-sell-5",
            symbol="QQQ",
            qty="5",
            filled_qty="5",
            filled_avg_price="500.25",
            filled_at=SINCE,
        ),
    ]

    [missed] = missed_orders(client, 4, SINCE, {"kelly-4-SPY-0-buy-10"})

    assert (missed.client_order_id, missed.symbol, missed.side, missed.qty) == (
        "kelly-4-QQQ-0-sell-5",
        "QQQ",
        "sell",
        5,
    )
    [fill] = missed.fills
    assert (fill.qty, fill.price, fill.filled_at) == (5, Decimal("500.25"), SINCE)
    request = client.get_orders.call_args.args[0]
    assert (request.status, request.after) == ("all", SINCE)


def test_missed_orders_unreachable_trusts_the_journal() -> None:
    client = MagicMock(spec=TradingClient)
    client.get_orders.side_effect = http_error(500)

    assert missed_orders(client, 4, SINCE, set()) == []
