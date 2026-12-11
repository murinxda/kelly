from typing import Any
from unittest.mock import MagicMock

import numpy as np
import pandas as pd
import pytest

from kelly.evaluation import backtest
from kelly.evaluation.metrics import quantile_crps

LEVELS = np.array([0.1, 0.5, 0.9])


def test_empirical_quantiles_scale_past_returns_to_the_last_close() -> None:
    # Every past 1-bar return is +10%: the whole baseline sits 10% above the last close.
    closes = np.array([100.0, 110.0, 121.0])
    assert backtest.empirical_quantiles(closes, 1, LEVELS) == pytest.approx([133.1] * 3)
    # Two bars ahead: one past 2-bar return, +21%.
    assert backtest.empirical_quantiles(closes, 2, LEVELS)[1] == pytest.approx(146.41)


def test_naive_scale_is_the_mean_one_bar_change() -> None:
    assert backtest.naive_scale(np.array([100.0, 102.0, 101.0, 104.0])) == 2.0


def test_score_forecast() -> None:
    # Context alternates 100 / 102: one-bar changes of 2 (the MASE scale).
    closes = np.array([100.0, 102.0] * 5)  # last close 102
    forecast = pd.DataFrame(
        [[100.0, 102.0, 104.0], [99.0, 102.0, 105.0]],
        index=pd.RangeIndex(1, 3, name="step"),
        columns=[0.1, 0.5, 0.9],
    )
    actuals = np.array([103.0, 108.0])

    rows = backtest.score_forecast(forecast, closes, actuals)

    first, second = rows
    assert [first["step"], second["step"]] == [1, 2]
    assert first["mase_timestral"] == pytest.approx(0.5)  # |103 - 102| / 2
    assert first["mase_random_walk"] == pytest.approx(0.5)  # last close is 102 too
    # Seasonal naive for step 1: the close 7 bars before the target bar, 102.
    assert first["mase_seasonal"] == pytest.approx(0.5)
    assert first["in80_timestral"] == 1.0
    assert second["in80_timestral"] == 0.0  # 108 is above the 90% quantile 105
    assert first["went_up"] == 1.0
    assert first["p_up"] == pytest.approx(0.5)  # last close is the median
    assert first["crps_timestral"] == pytest.approx(
        quantile_crps(np.array([100.0, 102.0, 104.0]), LEVELS, 103.0) / 102
    )


def test_run_backtest_forecasts_from_the_past_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Five trading days of 7 session bars, 9:00-15:00 New York (14:00-20:00 UTC).
    days = pd.bdate_range("2026-12-01", periods=5)
    bar_starts = pd.DatetimeIndex(
        [day + pd.Timedelta(hours=hour) for day in days for hour in range(14, 21)],
        tz="UTC",
    )
    monkeypatch.setattr(backtest, "session_bar_starts", lambda *args: bar_starts)
    monkeypatch.setattr(backtest, "holiday_flags", lambda *args: (set(), set()))
    fred = pd.DataFrame({"VIXCLS": [20.0]}, index=pd.to_datetime(["2026-11-25"]))
    monkeypatch.setattr(backtest, "get_fred_series", lambda *args: fred)
    closes = 100.0 + np.arange(len(bar_starts), dtype=float)
    bars = pd.DataFrame(
        {"close": closes},
        index=pd.MultiIndex.from_product([["SPY"], bar_starts]),
    )
    monkeypatch.setattr(backtest, "get_hourly_bars", lambda *args: bars)

    calls = []
    columns = []

    def fake_forecast(
        forecaster: Any,
        context_closes: np.ndarray,
        horizon: int,
        past: pd.DataFrame,
        known: pd.DataFrame,
    ) -> pd.DataFrame:
        calls.append((past.index, known.index))
        columns.append((list(past.columns), list(known.columns)))
        last = context_closes[-1]  # median at the last close, a 2-wide 80% range
        steps = pd.RangeIndex(1, horizon + 1, name="step")
        return pd.DataFrame({0.1: last - 1.0, 0.5: last, 0.9: last + 1.0}, index=steps)

    monkeypatch.setattr(backtest, "forecast_prices", fake_forecast)

    def extra_past(symbol: str, context: pd.DatetimeIndex) -> pd.DataFrame:
        return pd.DataFrame({"news": 0.0}, index=context)

    records = backtest.run_backtest(
        MagicMock(),
        MagicMock(),
        MagicMock(),
        days[-1].date(),
        symbols=("SPY",),
        extra_past=extra_past,
    )

    # Origins at 10:00, 12:00 and 15:00 New York, kept when the context has more than 7
    # bars and the 7 bars after the origin are in the data: those of days 2, 3 and 4.
    origins = pd.DatetimeIndex(records["origin"].unique())
    assert list(origins.day) == [2] * 3 + [3] * 3 + [4] * 3
    for (context, context_and_future), origin in zip(calls, origins, strict=True):
        # No look-ahead: the context ends with the bar just before the origin, and the
        # known covariates run 7 bars from the origin.
        assert context[-1] == bar_starts[bar_starts < origin][-1]
        assert context_and_future[-backtest.HORIZON] == origin
    # Prices rise by 1 per bar and the median stays at the last close: the error at step
    # h is h, and the MASE scale (mean one-bar change) is 1. So the actuals are the right
    # bars.
    assert (records["mase_timestral"] == records["step"]).all()
    assert (records["in80_timestral"] == (records["step"] <= 1)).all()
    assert (records["went_up"] == 1.0).all()
    assert all(past == ["VIXCLS", "news"] for past, _ in columns)
    assert "flag" not in columns[0][1]

    # An experiment's options: one origin a day, a known covariate added, a day skipped.
    def flag(symbol: str, bars: pd.DatetimeIndex) -> pd.DataFrame:
        return pd.DataFrame({"flag": 1}, index=bars)

    again = backtest.run_backtest(
        MagicMock(), MagicMock(), MagicMock(), days[-1].date(), symbols=("SPY",),
        origin_hours=(15,), extra_known=flag, keep=lambda symbol, future: (
            future[0].day != 3
        ),
    )  # fmt: skip

    assert list(pd.DatetimeIndex(again["origin"].unique()).day) == [2, 4]
    assert columns[-1] == (["VIXCLS"], [*columns[0][1], "flag"])
