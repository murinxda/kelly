from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pandas as pd
from alpaca.data.enums import Adjustment, DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.models import BarSet
from alpaca.data.models import Quote as AlpacaQuote
from alpaca.data.timeframe import TimeFrame

from kelly.data.market_data import SIP_DELAY, Quote, get_hourly_bars, get_latest_quotes

# 2026-12-07 is in winter: New York time = UTC - 5 hours.
START = datetime(2026, 12, 7, tzinfo=UTC)
# Session bars of a normal day, as session_bar_starts gives them: 9:00 to 15:00 New York.
SESSION = pd.date_range("2026-12-07 14:00", periods=7, freq="h", tz="UTC")


def make_client(utc_hours: list[str], closes: list[float]) -> MagicMock:
    timestamps = pd.to_datetime([f"2026-12-07 {hour}" for hour in utc_hours], utc=True)
    index = pd.MultiIndex.from_product(
        [["SPY"], timestamps], names=["symbol", "timestamp"]
    )
    client = MagicMock(spec=StockHistoricalDataClient)
    client.get_stock_bars.return_value = MagicMock(
        spec=BarSet, df=pd.DataFrame({"close": closes}, index=index)
    )
    return client


def test_keeps_regular_session() -> None:
    client = make_client(
        # 8:00 New York (pre-market), 9:00, 15:00, 16:00 (after hours)
        ["13:00", "14:00", "20:00", "21:00"],
        [1.0, 2.0, 3.0, 4.0],
    )

    bars = get_hourly_bars(client, ("SPY",), SESSION, end=START + timedelta(hours=23))

    assert bars["close"].tolist() == [2.0, 3.0]
    request = client.get_stock_bars.call_args.args[0]
    assert request.symbol_or_symbols == ["SPY"]
    assert request.start.replace(tzinfo=UTC) == SESSION[0]
    assert request.timeframe.value == TimeFrame.Hour.value
    assert request.adjustment == Adjustment.ALL
    assert request.feed == DataFeed.SIP


def test_drops_bars_after_early_close() -> None:
    # Close at 13:00 New York: session bars 9:00 to 12:00 (14:00 to 17:00 UTC). The 13:00
    # bar (18:00 UTC) holds closing-auction and after-hours trades: dropped.
    client = make_client(["14:00", "17:00", "18:00"], [1.0, 2.0, 3.0])

    bars = get_hourly_bars(
        client, ("SPY",), SESSION[:4], end=START + timedelta(hours=23)
    )

    assert bars["close"].tolist() == [1.0, 2.0]


def test_drops_bar_still_open_at_end() -> None:
    # 14:00 New York bar (19:00 UTC) runs until 20:00 UTC, after `end`: incomplete.
    client = make_client(["18:00", "19:00"], [1.0, 2.0])

    bars = get_hourly_bars(client, ("SPY",), SESSION, end=START + timedelta(hours=19.5))

    assert bars["close"].tolist() == [1.0]


def test_default_end_respects_sip_delay() -> None:
    client = make_client(["14:00"], [1.0])

    get_hourly_bars(client, ("SPY",), SESSION)

    request = client.get_stock_bars.call_args.args[0]
    # Alpaca's request stores `end` in UTC without a timezone.
    assert request.end.replace(tzinfo=UTC) <= datetime.now(UTC) - SIP_DELAY


def test_get_latest_quotes_from_iex() -> None:
    client = MagicMock(spec=StockHistoricalDataClient)
    client.get_stock_latest_quote.return_value = {
        "SPY": MagicMock(
            spec=AlpacaQuote, bid_price=600.1, ask_price=600.2, timestamp=START
        )
    }

    quotes = get_latest_quotes(client, ("SPY",))

    assert quotes == {"SPY": Quote(symbol="SPY", bid=600.1, ask=600.2, timestamp=START)}
    request = client.get_stock_latest_quote.call_args.args[0]
    assert request.feed == DataFeed.IEX
