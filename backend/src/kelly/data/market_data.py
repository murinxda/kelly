"""Hourly price bars for Kelly's universe, from Alpaca market data."""

from datetime import UTC, datetime, timedelta

import pandas as pd
from alpaca.data.enums import Adjustment, DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.models import BarSet
from alpaca.data.models import Quote as AlpacaQuote
from alpaca.data.requests import StockBarsRequest, StockLatestQuoteRequest
from alpaca.data.timeframe import TimeFrame
from pydantic import BaseModel

from kelly.settings import Settings

# On Alpaca's free plan, SIP history covers all US exchanges but not the latest 15 minutes.
SIP_DELAY = timedelta(minutes=16)


def make_data_client(settings: Settings) -> StockHistoricalDataClient:
    return StockHistoricalDataClient(
        api_key=settings.alpaca_api_key.get_secret_value(),
        secret_key=settings.alpaca_secret_key.get_secret_value(),
    )


def get_hourly_bars(
    client: StockHistoricalDataClient,
    symbols: tuple[str, ...],
    bar_starts: pd.DatetimeIndex,
    end: datetime | None = None,
) -> pd.DataFrame:
    """Adjusted SIP bars indexed by (symbol, UTC time), regular-session hours only
    (`bar_starts`). Only complete bars: one still open would look like a quiet hour."""
    end = end or datetime.now(UTC) - SIP_DELAY
    request = StockBarsRequest(
        symbol_or_symbols=list(symbols),
        timeframe=TimeFrame.Hour,
        start=bar_starts[0],
        end=end,
        adjustment=Adjustment.ALL,
        feed=DataFeed.SIP,
    )
    bars = client.get_stock_bars(request)
    assert isinstance(bars, BarSet)
    df = bars.df
    timestamps = pd.DatetimeIndex(df.index.get_level_values("timestamp"))
    complete = timestamps + pd.Timedelta(hours=1) <= pd.Timestamp(end)
    return df[timestamps.isin(bar_starts) & complete]


class Quote(BaseModel):
    symbol: str
    bid: float
    ask: float
    timestamp: datetime


def get_latest_quotes(
    client: StockHistoricalDataClient, symbols: tuple[str, ...]
) -> dict[str, Quote]:
    """Live bid and ask from IEX (real time on the free plan), for execution. IEX is one
    exchange: a side can be 0, so callers check the quote."""
    request = StockLatestQuoteRequest(
        symbol_or_symbols=list(symbols), feed=DataFeed.IEX
    )
    quotes = {}
    for symbol, quote in client.get_stock_latest_quote(request).items():
        assert isinstance(quote, AlpacaQuote)
        quotes[symbol] = Quote(
            symbol=symbol,
            bid=quote.bid_price,
            ask=quote.ask_price,
            timestamp=quote.timestamp,
        )
    return quotes
