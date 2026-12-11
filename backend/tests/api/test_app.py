import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal
from unittest.mock import MagicMock
from uuid import uuid4

import pandas as pd
import pytest
from alpaca.common.exceptions import APIError
from alpaca.data.models import Trade
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, OrderStatus, OrderType, PositionSide
from alpaca.trading.models import Order, TradeAccount
from alpaca.trading.models import Position as AlpacaPosition
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from kelly.api.app import (
    api_token,
    app,
    bar_closes,
    journal,
    last_spy_trade,
    spy_price,
    trading_client,
)
from kelly.journal.models import Cycle, Decision, Fill, TradeOrder
from kelly.journal.queries import make_engine, save_cycle

EXPIRES = datetime(2026, 12, 9, 20, 0, tzinfo=UTC)


def position(symbol: str, qty: str, value: str, pl: str) -> MagicMock:
    side = PositionSide.SHORT if qty.startswith("-") else PositionSide.LONG
    return MagicMock(
        spec=AlpacaPosition,
        symbol=symbol,
        qty=qty,
        side=side,
        market_value=value,
        unrealized_pl=pl,
    )


def trailing_stop(symbol: str, side: OrderSide, qty: str, trail: str) -> MagicMock:
    return MagicMock(
        spec=Order,
        id=uuid4(),
        symbol=symbol,
        type=OrderType.TRAILING_STOP,
        status=OrderStatus.NEW,
        side=side,
        qty=qty,
        trail_percent=trail,
    )


def held(symbol: str, direction: Literal["long", "short"]) -> Decision:
    return Decision(
        symbol=symbol,
        direction=direction,
        size=0.05,
        confidence=0.6,
        rationale=f"p_up says {direction}",
        thesis=f"{symbol} {direction} until the close",
        invalidation=Decimal(64) if direction == "short" else Decimal(170),
        target=Decimal(58) if direction == "short" else Decimal(190),
        horizon_hours=7,
        approved_size=0.05,
        approved_direction=direction,
        expires_at=EXPIRES,
    )


@pytest.fixture
def alpaca() -> MagicMock:
    """The production book after cycle 1: a short and a long, each with its stop, and one
    position Kelly holds no thesis for."""
    client = MagicMock(spec=TradingClient)
    client.get_account.return_value = MagicMock(
        spec=TradeAccount,
        equity="100000",
        cash="100000",
        buying_power="200000",
        shorting_enabled=True,
    )
    client.get_all_positions.return_value = [
        position("XLE", "-51", "-3100", "-25.5"),
        position("XLV", "17", "3200", "40"),
        position("GLD", "2", "500", "0"),
    ]
    client.get_orders.return_value = [
        trailing_stop("XLE", OrderSide.BUY, "51", "2.11"),
        trailing_stop("XLV", OrderSide.SELL, "17", "1.84"),
    ]
    return client


@pytest.fixture
def engine(file_engine: Engine) -> Engine:
    engine = file_engine
    save_cycle(
        engine,
        Cycle(
            started_at=datetime(2026, 12, 9, 15, 20, tzinfo=UTC),
            status="done",
            decisions=[held("XLE", "short"), held("XLV", "long")],
        ),
    )
    return engine


@pytest.fixture
def api(alpaca: MagicMock, engine: Engine) -> Iterator[TestClient]:
    app.dependency_overrides[trading_client] = lambda: alpaca
    app.dependency_overrides[journal] = lambda: engine
    app.dependency_overrides[api_token] = lambda: None  # open, as on a laptop
    # No close known yet: the actual closes are tested in test_evaluation.
    app.dependency_overrides[bar_closes] = lambda: lambda *_: pd.Series(dtype=float)
    app.dependency_overrides[spy_price] = lambda: lambda: 712.5
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_portfolio_shows_each_position_with_its_thesis(api: TestClient) -> None:
    body = api.get("/portfolio").json()

    assert (body["equity"], body["max_gross"], body["max_net"]) == (100000, 1.0, 0.5)
    assert body["gross"] == pytest.approx(0.068)  # 3.1% + 3.2% + 0.5%
    assert body["net"] == pytest.approx(0.006)
    assert (
        body["spy"] == 712.5
    )  # SPY's last trade, to compare Kelly with the market now
    xle, xlv, _ = body["positions"]
    assert xle["position"] == {
        "symbol": "XLE",
        "qty": -51,
        "side": "short",
        "market_value": -3100,
        "unrealized_pl": -25.5,
    }
    assert (xle["stop"]["side"], xle["stop"]["trail_percent"]) == ("buy", 2.11)
    thesis = xle["thesis"]
    assert (thesis["cycle_id"], thesis["direction"], thesis["approved_size"]) == (
        1,
        "short",
        0.05,
    )
    assert (thesis["thesis"], thesis["expires_at"]) == (
        "XLE short until the close",
        "2026-12-09T20:00:00Z",
    )
    # Decimal prices arrive as text: the dashboard turns them into numbers.
    assert (thesis["target"], thesis["invalidation"]) == ("58.0000", "64.0000")
    assert xlv["stop"]["trail_percent"] == 1.84
    assert xlv["thesis"]["thesis"] == "XLV long until the close"


def test_position_without_thesis_or_stop_is_still_shown(api: TestClient) -> None:
    gld = api.get("/portfolio").json()["positions"][2]

    assert (gld["position"]["symbol"], gld["thesis"], gld["stop"]) == (
        "GLD",
        None,
        None,
    )
    assert gld["closed_in"] is None  # no cycle decided on GLD: not Kelly's


def test_position_left_by_a_partly_filled_close_names_its_cycle(
    api: TestClient, engine: Engine
) -> None:
    # Cycle 2 decided GLD flat, and its close filled only partly: 2 shares are left.
    flat = Decision(
        symbol="GLD",
        direction="flat",
        size=0.0,
        confidence=0.5,
        rationale="no edge left",
        approved_size=0.0,
        approved_direction="flat",
    )
    cycle_id = save_cycle(
        engine,
        Cycle(
            started_at=datetime(2026, 12, 10, 15, 20, tzinfo=UTC),
            status="done",
            decisions=[held("XLE", "short"), held("XLV", "long"), flat],
        ),
    )

    xle, _, gld = api.get("/portfolio").json()["positions"]

    assert (gld["thesis"], gld["closed_in"]) == (None, cycle_id)
    assert (xle["thesis"]["cycle_id"], xle["closed_in"]) == (cycle_id, None)


def test_position_cut_to_flat_by_the_risk_engine_shows_its_thesis(
    api: TestClient, engine: Engine
) -> None:
    # The LLM said long on XLV, the risk engine approved flat: one explanation, the thesis.
    vetoed = held("XLV", "long")
    vetoed.approved_direction, vetoed.approved_size = "flat", 0.0
    cycle_id = save_cycle(
        engine,
        Cycle(
            started_at=datetime(2026, 12, 10, 15, 20, tzinfo=UTC),
            status="done",
            decisions=[held("XLE", "short"), vetoed],
        ),
    )

    xlv = api.get("/portfolio").json()["positions"][1]

    assert (xlv["thesis"]["cycle_id"], xlv["closed_in"]) == (cycle_id, None)


def test_spy_last_trade_is_read_from_market_data() -> None:
    data = MagicMock()
    data.get_stock_latest_trade.return_value = {
        "SPY": MagicMock(spec=Trade, price=712.5)
    }

    assert last_spy_trade(data) == 712.5


def test_spy_is_none_if_market_data_fails() -> None:
    data = MagicMock()
    data.get_stock_latest_trade.side_effect = APIError("market data is down")

    assert last_spy_trade(data) is None


def test_empty_journal_shows_the_book_without_theses(
    api: TestClient, tmp_path: Path
) -> None:
    empty = make_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    app.dependency_overrides[journal] = lambda: empty

    positions = api.get("/portfolio").json()["positions"]

    assert [p["thesis"] for p in positions] == [None, None, None]


def traded_cycle() -> Cycle:
    """Cycle 2: XLE short sent and half filled, as on the test account (D-036)."""
    order = TradeOrder(
        client_order_id="kelly-2-XLE-0-sell-79",
        symbol="XLE",
        side="sell",
        qty=79,
        limit_price=Decimal("60.69"),
        status="canceled",
        fills=[
            Fill(
                filled_at=datetime(2026, 12, 9, 15, 21, tzinfo=UTC),
                qty=51,
                price=Decimal("60.70"),
            )
        ],
    )
    return Cycle(
        started_at=datetime(2026, 12, 9, 17, 20, tzinfo=UTC),
        finished_at=datetime(2026, 12, 9, 17, 22, tzinfo=UTC),
        status="done",
        inputs={
            "equity": 100000.0,
            "signals": {"SPY": {"price": 724.96, "p_up": 0.52}},
            "positions": [
                {"symbol": "XLE", "qty": -31, "market_value": -3100.0},
                {"symbol": "XLV", "qty": 20, "market_value": 3200.0},
            ],
        },
        prompt="the prompt",
        llm_output={"submissions": []},
        decisions=[held("XLE", "short")],
        orders=[order],
    )


def test_cycles_newest_first_with_the_equity_each_saw(
    api: TestClient, engine: Engine
) -> None:
    save_cycle(engine, traded_cycle())

    body = api.get("/cycles").json()

    assert [(c["id"], c["status"], c["equity"], c["spy"]) for c in body] == [
        (2, "done", 100000.0, 724.96),
        (1, "done", None, None),  # saved without inputs
    ]
    # The book the cycle found: a 3.1% short and a 3.2% long.
    assert (body[0]["gross"], body[0]["net"]) == (
        pytest.approx(0.063),
        pytest.approx(0.001),
    )
    assert (body[1]["gross"], body[1]["net"]) == (None, None)
    assert [d["symbol"] for d in body[1]["decisions"]] == ["XLE", "XLV"]
    assert "prompt" not in body[0]
    assert [c["id"] for c in api.get("/cycles?limit=1").json()] == [2]
    assert api.get("/cycles?limit=0").status_code == 422


def test_one_cycle_in_full(api: TestClient, engine: Engine) -> None:
    cycle_id = save_cycle(engine, traded_cycle())

    body = api.get(f"/cycles/{cycle_id}").json()

    assert (body["cycle"]["prompt"], body["cycle"]["llm_output"]) == (
        "the prompt",
        {"submissions": []},
    )
    assert [d["symbol"] for d in body["decisions"]] == ["XLE"]
    (sent,) = body["orders"]
    assert (sent["order"]["client_order_id"], sent["order"]["status"]) == (
        "kelly-2-XLE-0-sell-79",
        "canceled",
    )
    assert [(f["qty"], f["price"]) for f in sent["fills"]] == [(51, "60.7000")]


def test_unknown_cycle_is_404(api: TestClient) -> None:
    response = api.get("/cycles/99")

    assert (response.status_code, response.json()) == (
        404,
        {"detail": "no cycle 99 in the journal"},
    )


def test_with_a_token_set_a_call_must_carry_it(api: TestClient) -> None:
    app.dependency_overrides[api_token] = lambda: "s3cret"

    assert api.get("/cycles").status_code == 401
    assert (
        api.get("/cycles", headers={"Authorization": "Bearer wrong"}).status_code == 401
    )
    assert (
        api.get("/cycles", headers={"Authorization": "Bearer s3cret"}).status_code
        == 200
    )
    # The health check stays open: the deploy script calls it without a token.
    assert api.get("/health").status_code == 200


def test_the_api_does_not_load_timestral() -> None:
    # In a fresh interpreter: this one has loaded it already for other tests. Timestral
    # and torch cost the API about 190 MB of RAM it never uses (only the worker forecasts).
    code = "import sys, kelly.api.app; print('torch' in sys.modules, 'timestral' in sys.modules)"
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )

    assert result.stdout.split() == ["False", "False"]
