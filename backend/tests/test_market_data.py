from datetime import UTC, datetime
from unittest.mock import MagicMock

import pandas as pd
from alpaca.data.enums import Adjustment, DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.models import BarSet
from alpaca.data.timeframe import TimeFrame

from kelly.market_data import get_hourly_bars


def test_get_hourly_bars_keeps_regular_session() -> None:
    # 2026-12-07 is in winter: New York time = UTC - 5 hours.
    timestamps = pd.to_datetime(
        [
            "2026-12-07 13:00",  # 8:00 New York, pre-market: dropped
            "2026-12-07 14:00",  # 9:00 New York: kept
            "2026-12-07 20:00",  # 15:00 New York: kept
            "2026-12-07 21:00",  # 16:00 New York, after hours: dropped
        ],
        utc=True,
    )
    index = pd.MultiIndex.from_product(
        [["SPY"], timestamps], names=["symbol", "timestamp"]
    )
    bars_df = pd.DataFrame({"close": [1.0, 2.0, 3.0, 4.0]}, index=index)
    client = MagicMock(spec=StockHistoricalDataClient)
    client.get_stock_bars.return_value = MagicMock(spec=BarSet, df=bars_df)

    bars = get_hourly_bars(client, ("SPY",), start=datetime(2026, 12, 7, tzinfo=UTC))

    assert bars["close"].tolist() == [2.0, 3.0]
    request = client.get_stock_bars.call_args.args[0]
    assert request.symbol_or_symbols == ["SPY"]
    assert request.timeframe.value == TimeFrame.Hour.value
    assert request.adjustment == Adjustment.ALL
    assert request.feed == DataFeed.IEX
