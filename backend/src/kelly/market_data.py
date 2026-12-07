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

# Liquid US ETFs and large caps, all easy to borrow so they can be shorted.
UNIVERSE = ("SPY", "QQQ", "XLK", "XLF", "XLE", "XLV", "AAPL", "MSFT", "NVDA")

# Hourly bars starting from 9:00 to 15:00 New York time: the regular session (9:30-16:00).
SESSION_HOURS = range(9, 16)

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
    start: datetime,
    end: datetime | None = None,
) -> pd.DataFrame:
    """Bars indexed by (symbol, timestamp in UTC), with open, high, low, close, volume.

    Prices are adjusted for splits and dividends. The SIP feed covers all US exchanges
    (100% of volume); `end` defaults to now minus SIP_DELAY, the latest data the free plan
    allows. Only complete bars are kept: a bar still open at `end` would look like a quiet
    hour.
    """
    end = end or datetime.now(UTC) - SIP_DELAY
    request = StockBarsRequest(
        symbol_or_symbols=list(symbols),
        timeframe=TimeFrame.Hour,
        start=start,
        end=end,
        adjustment=Adjustment.ALL,
        feed=DataFeed.SIP,
    )
    bars = client.get_stock_bars(request)
    assert isinstance(bars, BarSet)
    df = bars.df
    timestamps = pd.DatetimeIndex(df.index.get_level_values("timestamp"))
    hours = timestamps.tz_convert("America/New_York").hour
    complete = timestamps + pd.Timedelta(hours=1) <= pd.Timestamp(end)
    return df[hours.isin(SESSION_HOURS) & complete]


class Quote(BaseModel):
    symbol: str
    bid: float
    ask: float
    timestamp: datetime


def get_latest_quotes(
    client: StockHistoricalDataClient, symbols: tuple[str, ...]
) -> dict[str, Quote]:
    """Live best bid and ask per symbol, from the IEX feed (real time on the free plan).

    Used at execution, not to decide. IEX is a single exchange: a bid or ask can be 0 when
    IEX has no order on that side, so callers must check the quote before using it.
    """
    request = StockLatestQuoteRequest(
        symbol_or_symbols=list(symbols), feed=DataFeed.IEX
    )
    quotes = client.get_stock_latest_quote(request)
    return {
        symbol: Quote(
            symbol=symbol,
            bid=quote.bid_price,
            ask=quote.ask_price,
            timestamp=quote.timestamp,
        )
        for symbol, quote in quotes.items()
        if isinstance(quote, AlpacaQuote)
    }
