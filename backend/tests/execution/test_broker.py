from unittest.mock import MagicMock

import pytest
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import AssetBorrowStatus, PositionSide
from alpaca.trading.models import Asset, Clock, TradeAccount
from alpaca.trading.models import Position as AlpacaPosition
from pydantic import ValidationError

from kelly.execution.broker import (
    Account,
    Position,
    get_account,
    get_borrowable,
    get_positions,
    market_is_open,
)


def test_get_account() -> None:
    client = MagicMock(spec=TradingClient)
    client.get_account.return_value = MagicMock(
        spec=TradeAccount,
        equity="100000.5",
        cash="60000",
        buying_power="200000",
        shorting_enabled=True,
    )

    assert get_account(client) == Account(
        equity=100000.5, cash=60000, buying_power=200000, shorting_enabled=True
    )


def test_get_positions_long_and_short() -> None:
    client = MagicMock(spec=TradingClient)
    client.get_all_positions.return_value = [
        MagicMock(
            spec=AlpacaPosition,
            symbol="SPY",
            qty="10",
            side=PositionSide.LONG,
            market_value="6000",
            unrealized_pl="120.5",
        ),
        MagicMock(
            spec=AlpacaPosition,
            symbol="QQQ",
            qty="-5",
            side=PositionSide.SHORT,
            market_value="-2500",
            unrealized_pl="-40",
        ),
    ]

    assert get_positions(client) == [
        Position(
            symbol="SPY", qty=10, side="long", market_value=6000, unrealized_pl=120.5
        ),
        Position(
            symbol="QQQ", qty=-5, side="short", market_value=-2500, unrealized_pl=-40
        ),
    ]


def test_get_account_fails_on_missing_equity() -> None:
    # A missing equity must stop the cycle, not read as 0 (D-014).
    client = MagicMock(spec=TradingClient)
    client.get_account.return_value = MagicMock(
        spec=TradeAccount,
        equity=None,
        cash="60000",
        buying_power="200000",
        shorting_enabled=True,
    )

    with pytest.raises(ValidationError):
        get_account(client)


def test_get_positions_fails_on_unexpected_item() -> None:
    # Skipping it would make Kelly believe the position is closed (D-014).
    client = MagicMock(spec=TradingClient)
    client.get_all_positions.return_value = [{"symbol": "SPY", "qty": "10"}]

    with pytest.raises(TypeError, match="unexpected position"):
        get_positions(client)


@pytest.mark.parametrize("is_open", [True, False])
def test_market_is_open(is_open: bool) -> None:
    client = MagicMock(spec=TradingClient)
    client.get_clock.return_value = MagicMock(spec=Clock, is_open=is_open)

    assert market_is_open(client) is is_open


def test_market_is_open_fails_on_unexpected_answer() -> None:
    # Neither open nor closed: the cycle stops rather than guess (D-014).
    client = MagicMock(spec=TradingClient)
    client.get_clock.return_value = {"is_open": True}

    with pytest.raises(TypeError, match="unexpected clock"):
        market_is_open(client)


def test_borrowable_needs_shortable_and_easy_to_borrow() -> None:
    assets = {
        "SPY": (True, AssetBorrowStatus.EASY_TO_BORROW),
        "XLE": (True, AssetBorrowStatus.HARD_TO_BORROW),
        "NVDA": (False, AssetBorrowStatus.EASY_TO_BORROW),
        "QQQ": (True, None),  # Alpaca sent no borrow status
    }
    client = MagicMock(spec=TradingClient)
    client.get_asset.side_effect = lambda symbol: MagicMock(
        spec=Asset, shortable=assets[symbol][0], borrow_status=assets[symbol][1]
    )

    assert get_borrowable(client, tuple(assets)) == {"SPY"}
