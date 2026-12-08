"""Read-only access to the Alpaca paper account."""

from alpaca.trading.client import TradingClient
from alpaca.trading.models import Clock, TradeAccount
from alpaca.trading.models import Position as AlpacaPosition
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
    # Alpaca sends amounts as strings; pydantic converts them and raises if one is missing,
    # instead of Kelly believing its equity is 0 (D-014).
    return Account(
        equity=account.equity,
        cash=account.cash,
        buying_power=account.buying_power,
        shorting_enabled=bool(account.shorting_enabled),
    )


def get_positions(client: TradingClient) -> list[Position]:
    positions = []
    for position in client.get_all_positions():
        # Never skip an unexpected item: a missing position would look like a flat book
        # (D-014).
        assert isinstance(position, AlpacaPosition)
        positions.append(
            Position(
                symbol=position.symbol,
                qty=position.qty,
                side=position.side.value,
                market_value=position.market_value,
            )
        )
    return positions


def market_is_open(client: TradingClient) -> bool:
    """Whether the regular session is open now, from Alpaca's clock (holidays and early
    closes included). The risk engine allows no change while it is closed."""
    clock = client.get_clock()
    # An unexpected answer stops the cycle rather than read as open or closed (D-014).
    assert isinstance(clock, Clock) and isinstance(clock.is_open, bool)
    return clock.is_open


if __name__ == "__main__":
    client = make_client(Settings())
    print(get_account(client))
    print(f"Market open: {market_is_open(client)}")
    for position in get_positions(client):
        print(position)
