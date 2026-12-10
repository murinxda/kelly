"""Checks on the test paper account: what Alpaca accepts around trailing stops (step 7).

Their answers decide how execution builds orders (D-021, D-025):
1. a GTC trailing stop (buy) on a short position;
2. shrinking a resting stop (replace its qty), then selling the shares it freed;
3. a buy that adds to a long while its sell stop rests ("potential wash trade"?);
4. a flip in one order: selling more than the long held.

Real orders on the paper account named in `.env`, a few shares of one cheap symbol. Every
order it places is cancelled and the position closed at the end, even after an error.
Run while the market is open: `uv run python scripts/paper_checks.py`.
"""

import time
from collections.abc import Callable

from alpaca.common.exceptions import APIError
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, QueryOrderStatus, TimeInForce
from alpaca.trading.models import Asset, Order
from alpaca.trading.models import Position as AlpacaPosition
from alpaca.trading.requests import (
    GetOrdersRequest,
    MarketOrderRequest,
    ReplaceOrderRequest,
    TrailingStopOrderRequest,
)

from kelly.execution.broker import make_client, market_is_open
from kelly.settings import get_settings

SYMBOL = "F"  # cheap, liquid, easy to borrow; outside Kelly's universe
TRAIL_PERCENT = 3.0


def market(client: TradingClient, side: OrderSide, qty: int) -> Order:
    """A market order, waited on until it fills: a stop or an opposite order sent while
    it is still open would be rejected for that reason, not the one being checked."""
    order = client.submit_order(
        MarketOrderRequest(
            symbol=SYMBOL, qty=qty, side=side, time_in_force=TimeInForce.DAY
        )
    )
    assert isinstance(order, Order)
    for _ in range(120):
        order = client.get_order_by_id(order.id)
        assert isinstance(order, Order)
        if order.status.value in ("filled", "rejected", "canceled"):
            break
        time.sleep(0.5)
    print(f"  {side.value} {qty} {SYMBOL}: {order.status.value}")
    if order.status.value != "filled":
        raise RuntimeError(f"{side.value} {qty} {SYMBOL} not filled after 60 s")
    return order


def trailing_stop(client: TradingClient, side: OrderSide, qty: int) -> Order:
    order = client.submit_order(
        TrailingStopOrderRequest(
            symbol=SYMBOL,
            qty=qty,
            side=side,
            time_in_force=TimeInForce.GTC,
            trail_percent=TRAIL_PERCENT,
        )
    )
    assert isinstance(order, Order)
    print(f"  trailing stop {side.value} {qty}: {order.status.value}")
    return order


def attempt(label: str, action: Callable[[], None]) -> None:
    """Run one check and print Alpaca's answer, accepted or rejected."""
    print(label)
    try:
        action()
    except APIError as error:
        print(f"  REJECTED: {error}")
    except RuntimeError as error:
        print(f"  NOT CHECKED: {error}")


def position_qty(client: TradingClient) -> int:
    for p in client.get_all_positions():
        assert isinstance(p, AlpacaPosition)
        if p.symbol == SYMBOL:
            return int(float(p.qty))
    return 0


def clean_up(client: TradingClient) -> None:
    """Cancel every open order on the symbol and close the position, waiting for each:
    on paper, cancels and fills take seconds to a minute, and a close sent while the stop
    still rests is refused (the stop holds the shares)."""
    request = GetOrdersRequest(status=QueryOrderStatus.OPEN, symbols=[SYMBOL])
    for order in client.get_orders(request):
        assert isinstance(order, Order)
        try:
            client.cancel_order_by_id(order.id)
        except APIError:
            pass  # filled in the meantime: Alpaca's list of open orders lags a second
    for _ in range(60):
        if not client.get_orders(request):
            break
        time.sleep(1)
    if position_qty(client):
        client.close_position(SYMBOL)
        for _ in range(60):
            if not position_qty(client):
                break
            time.sleep(2)
    print(f"  clean up: {SYMBOL} position {position_qty(client)}")


def run(client: TradingClient) -> None:
    def check_short_stop() -> None:
        market(client, OrderSide.SELL, 2)
        trailing_stop(client, OrderSide.BUY, 2)

    def check_shrink_then_sell() -> None:
        market(client, OrderSide.BUY, 3)
        stop = trailing_stop(client, OrderSide.SELL, 3)
        resized = client.replace_order_by_id(stop.id, ReplaceOrderRequest(qty=2))
        assert isinstance(resized, Order)
        print(f"  stop resized to 2: {resized.status.value}")
        time.sleep(5)  # a replace, like a cancel, takes a moment on paper
        market(client, OrderSide.SELL, 1)

    def check_add_under_stop() -> None:
        market(client, OrderSide.BUY, 2)
        trailing_stop(client, OrderSide.SELL, 2)
        market(client, OrderSide.BUY, 1)

    def check_flip() -> None:
        market(client, OrderSide.BUY, 2)
        market(client, OrderSide.SELL, 4)
        print(f"  position after: {position_qty(client)}")

    checks = [
        ("1. GTC trailing stop on a short", check_short_stop),
        ("2. Shrink a resting stop, then sell the freed share", check_shrink_then_sell),
        ("3. Buy to add to a long while its sell stop rests", check_add_under_stop),
        ("4. Flip in one order: sell 4 on a long of 2", check_flip),
    ]
    for label, check in checks:
        try:
            attempt(label, check)
        finally:
            clean_up(client)


if __name__ == "__main__":
    client = make_client(get_settings())
    assert market_is_open(client), "run while the market is open"
    asset = client.get_asset(SYMBOL)
    assert isinstance(asset, Asset) and asset.borrow_status == "easy_to_borrow", (
        f"{SYMBOL} is not easy to borrow"
    )
    assert position_qty(client) == 0, f"the account already holds {SYMBOL}"
    run(client)
