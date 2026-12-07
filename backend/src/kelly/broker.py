"""Read-only access to the Alpaca paper account."""

from alpaca.trading.client import TradingClient
from alpaca.trading.models import Position as AlpacaPosition
from alpaca.trading.models import TradeAccount
from pydantic import BaseModel

from kelly.settings import Settings


class Account(BaseModel):
    equity: float
    cash: float
    buying_power: float
    shorting_enabled: bool


class Position(BaseModel):
    symbol: str
    qty: float
    side: str
    market_value: float


def make_client(settings: Settings) -> TradingClient:
    """Client for the paper account only: Kelly never trades real money."""
    return TradingClient(
        api_key=settings.alpaca_api_key.get_secret_value(),
        secret_key=settings.alpaca_secret_key.get_secret_value(),
        paper=True,
    )


def get_account(client: TradingClient) -> Account:
    account = client.get_account()
    assert isinstance(account, TradeAccount)
    return Account(
        equity=float(account.equity or 0),
        cash=float(account.cash or 0),
        buying_power=float(account.buying_power or 0),
        shorting_enabled=bool(account.shorting_enabled),
    )


def get_positions(client: TradingClient) -> list[Position]:
    positions = client.get_all_positions()
    return [
        Position(
            symbol=position.symbol,
            qty=float(position.qty),
            side=position.side.value,
            market_value=float(position.market_value or 0),
        )
        for position in positions
        if isinstance(position, AlpacaPosition)
    ]


if __name__ == "__main__":
    client = make_client(Settings())
    print(get_account(client))
    for position in get_positions(client):
        print(position)
