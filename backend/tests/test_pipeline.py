from datetime import date
from typing import Any
from unittest.mock import MagicMock

import numpy as np
import pandas as pd
import pytest

from kelly import pipeline

# Three trading days of 7 session bars (9:00-15:00 New York = 14:00-20:00 UTC in winter).
DAYS = ["2026-12-07", "2026-12-08", "2026-12-09"]
BAR_STARTS = pd.DatetimeIndex(
    [f"{day} {hour}:00" for day in DAYS for hour in range(14, 21)], tz="UTC"
)


def test_forecast_universe(monkeypatch: pytest.MonkeyPatch) -> None:
    today = date(2026, 12, 8)  # bars up to today; the 9th is the future
    monkeypatch.setattr(pipeline, "UNIVERSE", ("SPY", "QQQ"))
    monkeypatch.setattr(pipeline, "session_bar_starts", lambda *args: BAR_STARTS)
    monkeypatch.setattr(pipeline, "holiday_flags", lambda *args: (set(), set()))
    fred = pd.DataFrame({"VIXCLS": [20.0]}, index=pd.to_datetime(["2026-12-04"]))
    monkeypatch.setattr(pipeline, "get_fred_series", lambda *args: fred)

    def fake_bars(client: Any, symbols: tuple[str, ...], bar_starts: pd.DatetimeIndex):
        assert bar_starts.equals(BAR_STARTS[:14])  # only up to today
        index = pd.MultiIndex.from_product(
            [symbols, bar_starts], names=["symbol", "timestamp"]
        )
        return pd.DataFrame({"close": np.arange(len(index), dtype=float)}, index=index)

    monkeypatch.setattr(pipeline, "get_hourly_bars", fake_bars)

    calls = []

    def fake_forecast(
        forecaster: Any,
        closes: np.ndarray,
        horizon: int,
        past: pd.DataFrame,
        known: pd.DataFrame,
    ):
        calls.append((closes, horizon, past, known))
        last = closes[-1]  # flat forecast: median at the last close
        return pd.DataFrame(
            [[last - 1, last, last + 1]], index=[horizon], columns=[0.1, 0.5, 0.9]
        )

    monkeypatch.setattr(pipeline, "forecast_prices", fake_forecast)

    table, forecasts = pipeline.forecast_universe(
        MagicMock(), MagicMock(), MagicMock(), today
    )

    assert list(table.index) == ["SPY", "QQQ"]
    assert table.loc["QQQ", "last_close"] == 27.0  # QQQ's own last bar, not SPY's
    assert table.loc["SPY", "median_return"] == 0.0
    # The full forecast of each symbol is kept, not only its signals.
    assert list(forecasts) == ["SPY", "QQQ"]
    assert forecasts["QQQ"][0.5].iloc[-1] == 27.0  # median at the horizon
    closes, horizon, past, known = calls[0]
    assert len(closes) == 14 and horizon == pipeline.HORIZON
    assert past["VIXCLS"].tolist() == [20.0] * 14
    assert len(known) == 14 + pipeline.HORIZON
    assert known.index[-1] == BAR_STARTS[-1]  # the future is the 9th's session
