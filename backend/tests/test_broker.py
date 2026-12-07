from unittest.mock import MagicMock

from alpaca.trading.client import TradingClient
from alpaca.trading.enums import PositionSide
from alpaca.trading.models import Position as AlpacaPosition
from alpaca.trading.models import TradeAccount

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
