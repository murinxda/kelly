"""Hourly price bars for Kelly's universe, from Alpaca market data."""

from datetime import datetime

import pandas as pd
from alpaca.data.enums import Adjustment, DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.models import BarSet
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame

from kelly.settings import Settings

# Liquid US ETFs and large caps, all easy to borrow so they can be shorted.
UNIVERSE = ("SPY", "QQQ", "XLK", "XLF", "XLE", "XLV", "AAPL", "MSFT", "NVDA")

# Hourly bars starting from 9:00 to 15:00 New York time: the regular session (9:30-16:00).
SESSION_HOURS = range(9, 16)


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

    Prices are adjusted for splits and dividends. The free IEX feed is used: prices are
    representative for liquid symbols, volumes are only IEX's share of the market.
    """
    request = StockBarsRequest(
        symbol_or_symbols=list(symbols),
        timeframe=TimeFrame.Hour,
        start=start,
        end=end,
        adjustment=Adjustment.ALL,
        feed=DataFeed.IEX,
    )
    bars = client.get_stock_bars(request)
    assert isinstance(bars, BarSet)
    df = bars.df
    timestamps = pd.DatetimeIndex(df.index.get_level_values("timestamp"))
    hours = timestamps.tz_convert("America/New_York").hour
    return df[hours.isin(SESSION_HOURS)]
