from unittest.mock import MagicMock

import pytest
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import PositionSide
from alpaca.trading.models import Position as AlpacaPosition
from alpaca.trading.models import TradeAccount
from pydantic import ValidationError

from kelly.broker import Account, Position, get_account, get_positions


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
        ),
        MagicMock(
            spec=AlpacaPosition,
            symbol="QQQ",
            qty="-5",
            side=PositionSide.SHORT,
            market_value="-2500",
        ),
    ]

    assert get_positions(client) == [
        Position(symbol="SPY", qty=10, side="long", market_value=6000),
        Position(symbol="QQQ", qty=-5, side="short", market_value=-2500),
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

    with pytest.raises(AssertionError):
        get_positions(client)
