from datetime import UTC, date, datetime
from typing import Any
from unittest.mock import MagicMock

import numpy as np
import pandas as pd
import pytest

from kelly.data.market_data import Quote
from kelly.forecast import pipeline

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
    # A live quote for SPY only: QQQ falls back to its last close.
    spy = Quote(
        symbol="SPY", bid=13.4, ask=13.6, timestamp=datetime(2026, 12, 8, tzinfo=UTC)
    )
    monkeypatch.setattr(pipeline, "get_latest_quotes", lambda *args: {"SPY": spy})

    table, forecasts = pipeline.forecast_universe(
        MagicMock(), MagicMock(), MagicMock(), today
    )

    assert list(table.index) == ["SPY", "QQQ"]
    assert table.loc["QQQ", "last_close"] == 27.0  # QQQ's own last bar, not SPY's
    # SPY's signals are measured from its live mid, 13.5, not its last close, 13: the
    # median (13) is below it, and the price ends above it with 30% odds, not 50%.
    assert table.loc["SPY", "last_close"] == 13.0
    assert table.loc["SPY", "price"] == pytest.approx(13.5)
    assert table.loc["SPY", "median_return"] == pytest.approx(13 / 13.5 - 1)
    assert table.loc["SPY", "p_up"] == pytest.approx(0.3)
    assert table.loc["QQQ", "price"] == 27.0
    assert table.loc["QQQ", "median_return"] == 0.0
    # The full forecast of each symbol is kept, not only its signals.
    assert list(forecasts) == ["SPY", "QQQ"]
    assert forecasts["QQQ"][0.5].iloc[-1] == 27.0  # median at the horizon
    closes, horizon, past, known = calls[0]
    assert len(closes) == 14 and horizon == pipeline.HORIZON
    assert past["VIXCLS"].tolist() == [20.0] * 14
    assert len(known) == 14 + pipeline.HORIZON
    assert known.index[-1] == BAR_STARTS[-1]  # the future is the 9th's session
    assert (
        "earnings_day" not in known
    )  # no earnings flag live: it failed its rule (D-061)
    # Each forecast carries the bars it forecasts and the closes before them.
    assert forecasts["SPY"].attrs["bar_starts"][0] == "2026-12-09T14:00:00+00:00"
    assert forecasts["SPY"].attrs["closes"][-1] == ["2026-12-08T20:00:00+00:00", 13.0]


def test_forecast_record_keeps_a_few_quantiles_with_their_times() -> None:
    forecast = pd.DataFrame(
        [[99.0, 99.5, 100.0, 100.5, 101.0], [98.0, 99.0, 100.0, 101.0, 102.0]],
        index=pd.RangeIndex(1, 3, name="step"),
        # Timestral's levels are floats: 0.25 may come as 0.25000001.
        columns=[0.01, 0.1, 0.5, 0.75000001, 0.99],
    )
    forecast.attrs["bar_starts"] = [
        "2026-12-09T14:00:00+00:00",
        "2026-12-09T15:00:00+00:00",
    ]
    forecast.attrs["closes"] = [["2026-12-08T20:00:00+00:00", 100.0]]

    record = pipeline.forecast_record({"SPY": forecast})

    assert record == {
        "SPY": {
            "closes": [["2026-12-08T20:00:00+00:00", 100.0]],
            # 0.01 and 0.99 are not kept.
            "forecast": [
                {
                    "time": "2026-12-09T14:00:00+00:00",
                    "q10": 99.5,
                    "q50": 100.0,
                    "q75": 100.5,
                },
                {
                    "time": "2026-12-09T15:00:00+00:00",
                    "q10": 99.0,
                    "q50": 100.0,
                    "q75": 101.0,
                },
            ],
        }
    }


@pytest.mark.parametrize(("bid", "ask"), [(0.0, 101.0), (99.0, 0.0)])
def test_live_price_falls_back_to_the_last_close(bid: float, ask: float) -> None:
    quote = Quote(
        symbol="SPY", bid=bid, ask=ask, timestamp=datetime(2026, 12, 8, tzinfo=UTC)
    )

    assert pipeline.live_price(quote, 100.0) == 100.0
    assert pipeline.live_price(None, 100.0) == 100.0
