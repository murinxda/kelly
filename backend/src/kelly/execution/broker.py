"""Read-only access to the Alpaca paper account."""

from collections.abc import Iterable

from alpaca.trading.client import TradingClient
from alpaca.trading.enums import AssetBorrowStatus
from alpaca.trading.models import Asset, Clock, TradeAccount
from alpaca.trading.models import Position as AlpacaPosition
from pydantic import BaseModel

from kelly.settings import Settings, get_settings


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
    unrealized_pl: float | None = None  # for the dashboard; the cycle does not use it


def weights(positions: Iterable[Position], equity: float) -> dict[str, float]:
    """Each position's signed weight, as the risk engine counts it: its market value over
    equity, negative for a short (Alpaca's market value is signed)."""
    return {p.symbol: p.market_value / equity for p in positions}


def exposure(weights: Iterable[float]) -> tuple[float, float]:
    """Gross exposure (the sum of absolute weights) and net exposure (longs minus
    shorts)."""
    weights = list(weights)
    return sum(abs(w) for w in weights), sum(weights)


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
        if not isinstance(position, AlpacaPosition):
            raise TypeError(f"unexpected position from Alpaca: {position!r}")
        positions.append(
            Position(
                symbol=position.symbol,
                qty=position.qty,
                side=position.side.value,
                market_value=position.market_value,
                unrealized_pl=position.unrealized_pl,
            )
        )
    return positions


def market_is_open(client: TradingClient) -> bool:
    """Whether the regular session is open now, from Alpaca's clock (holidays and early
    closes included). The risk engine allows no change while it is closed."""
    clock = client.get_clock()
    # An unexpected answer stops the cycle rather than read as open or closed (D-014).
    if not (isinstance(clock, Clock) and isinstance(clock.is_open, bool)):
        raise TypeError(f"unexpected clock from Alpaca: {clock!r}")
    return clock.is_open


def get_borrowable(client: TradingClient, symbols: tuple[str, ...]) -> set[str]:
    """The symbols Kelly may open or grow a short on: shortable and easy to borrow (D-031).

    Read each cycle: a symbol can become hard to borrow from one day to the next. Alpaca's
    `easy_to_borrow` flag is deprecated; `borrow_status` replaces it.
    """
    borrowable = set()
    for symbol in symbols:
        asset = client.get_asset(symbol)
        assert isinstance(asset, Asset)
        if asset.shortable and asset.borrow_status == AssetBorrowStatus.EASY_TO_BORROW:
            borrowable.add(symbol)
    return borrowable


if __name__ == "__main__":
    client = make_client(get_settings())
    print(get_account(client))
    print(f"Market open: {market_is_open(client)}")
    for position in get_positions(client):
        print(position)
