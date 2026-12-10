"""Rolling backtest of Timestral's forecasts against naive baselines.

At many past origins, each symbol is forecast exactly as live (same context length, same
covariates, same horizon), from the bars before the origin only, then compared with the
closes that followed. Baselines:
- random walk: the next prices equal the last close (point forecast, for MASE);
- seasonal naive: each hour repeats the close of the same session hour one day earlier
  (7 bars back; point forecast, for MASE);
- empirical: the last close times the quantiles of the symbol's past h-bar returns over the
  same context (a distribution, for CRPS and coverage).
"""

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.trading.client import TradingClient

from kelly.data.calendar import holiday_flags, known_covariates, session_bar_starts
from kelly.data.fred import FRED_SERIES, align_to_bars, get_fred_series
from kelly.data.market_data import UNIVERSE, get_hourly_bars
from kelly.forecast.pipeline import HISTORY_DAYS, HORIZON
from kelly.forecast.signals import compute_signals
from kelly.forecast.timestral import forecast_prices
from kelly.risk.engine import MIN_EDGE

if TYPE_CHECKING:  # loaded only when the model is (timestral.load_forecaster): the
    # API imports this module and must not load Timestral and torch
    from timestral import TimestralForecaster

# The last run's results, frozen for the API (python -m kelly.evaluation.backtest --json): the
# backtest takes minutes of Timestral, too long for each call. Part of the package, so
# it goes into the image.
RESULTS_FILE = Path(__file__).with_name("backtest_results.json")
TEST_SESSIONS = 30  # trading days with origins: about six weeks
# First forecast bar of each origin, New York time. Live cycles run at about :20 past the
# hour after the open, midday and before the close; the last complete bar is then the
# previous hour (SIP delay), so the forecast starts at the current hour's bar.
ORIGIN_HOURS = (10, 12, 15)
SESSION_BARS = (
    7  # bars per full session: the seasonal naive repeats the previous session
)


def quantile_crps(prices: np.ndarray, levels: np.ndarray, actual: float) -> float:
    """CRPS of a forecast given as quantiles: twice the mean pinball loss over the levels.

    The pinball loss of the q-level quantile punishes an outcome above it by q per unit of
    error and below it by 1 - q. Averaged over many levels it approximates the CRPS, which
    for a point forecast (all quantiles equal) is the absolute error. Lower is better, in
    price units.
    """
    error = actual - prices
    pinball = np.maximum(levels * error, (levels - 1) * error)
    return float(2 * pinball.mean())


def empirical_quantiles(
    closes: np.ndarray, step: int, levels: np.ndarray
) -> np.ndarray:
    """Baseline distribution `step` bars ahead: the last close times (1 + the quantiles of
    every past `step`-bar return in `closes`)."""
    returns = closes[step:] / closes[:-step] - 1
    return closes[-1] * (1 + np.quantile(returns, levels))


def naive_scale(closes: np.ndarray) -> float:
    """MASE's denominator: the mean absolute one-bar change over the context (the in-sample
    error of a one-step random walk)."""
    return float(np.mean(np.abs(np.diff(closes))))


def score_forecast(
    forecast: pd.DataFrame, closes: np.ndarray, actuals: np.ndarray
) -> list[dict[str, float]]:
    """One row of scores per step ahead, for one symbol at one origin.

    `forecast` comes from forecast_prices (rows: steps, columns: quantile levels),
    `closes` is the context it was given, `actuals` the closes that followed (one per step).
    CRPS is relative to the last close (comparable across symbols); MASE divides each
    absolute error by naive_scale, so the random walk's MASE grows with the step.
    """
    levels = np.array(forecast.columns, dtype=float)
    last_close = float(closes[-1])
    scale = naive_scale(closes)
    rows = []
    for step, actual in zip(forecast.index, actuals, strict=True):
        prices = forecast.loc[step].to_numpy(dtype=float)
        baseline = empirical_quantiles(closes, step, levels)
        # Same session hour one day earlier (on an early-close day, 7 bars back is not
        # quite the same hour: accepted, it is a baseline).
        seasonal = closes[step - 1 - SESSION_BARS]
        rows.append(
            {
                "step": step,
                "crps_timestral": quantile_crps(prices, levels, actual) / last_close,
                "crps_empirical": quantile_crps(baseline, levels, actual) / last_close,
                "mase_timestral": abs(actual - forecast.loc[step, 0.5]) / scale,
                "mase_random_walk": abs(actual - last_close) / scale,
                "mase_seasonal": abs(actual - seasonal) / scale,
                "in80_timestral": float(
                    forecast.loc[step, 0.1] <= actual <= forecast.loc[step, 0.9]
                ),
                "in80_empirical": float(
                    baseline[levels == 0.1][0] <= actual <= baseline[levels == 0.9][0]
                ),
                "p_up": compute_signals(forecast.loc[:step], last_close).p_up,
                "went_up": float(actual > last_close),
            }
        )
    return rows


SCORE_COLUMNS = [
    "crps_timestral", "crps_empirical",
    "mase_timestral", "mase_random_walk", "mase_seasonal",
    "in80_timestral", "in80_empirical",
]  # fmt: skip


def summarize(records: pd.DataFrame, by: str) -> pd.DataFrame:
    """Mean of every score per `by` (symbol or step), CRPS in basis points of the price."""
    scores = records.groupby(by)[SCORE_COLUMNS].mean()
    scores[["crps_timestral", "crps_empirical"]] *= 10_000
    return scores


def calibration_table(records: pd.DataFrame) -> pd.DataFrame:
    """Is p_up calibrated, in the bands the risk engine uses (D-023)? Per band: how many
    forecasts, their mean p_up, and the share that actually ended above the last close."""
    band = np.select(
        [records["p_up"] <= 0.5 - MIN_EDGE, records["p_up"] >= 0.5 + MIN_EDGE],
        [
            f"short (p_up <= {0.5 - MIN_EDGE:.2f})",
            f"long (p_up >= {0.5 + MIN_EDGE:.2f})",
        ],
        default="no edge",
    )
    return records.groupby(band).agg(
        count=("p_up", "size"), mean_p_up=("p_up", "mean"), share_up=("went_up", "mean")
    )


def run_backtest(
    trading: TradingClient,
    data: StockHistoricalDataClient,
    forecaster: "TimestralForecaster",
    today: date,
) -> pd.DataFrame:
    """Scores of every (origin, symbol, step), forecast as live from the bars before the
    origin only. Data is fetched once; each forecast slices it at its origin."""
    # Six weeks of origins, plus the live context before the first one.
    start = today - timedelta(days=HISTORY_DAYS + 2 * TEST_SESSIONS)
    calendar_end = today + timedelta(days=10)
    bar_starts = session_bar_starts(trading, start, calendar_end)
    early_closes, before_holidays = holiday_flags(trading, start, calendar_end)
    bars = get_hourly_bars(data, UNIVERSE, bar_starts[bar_starts.date <= today])
    fred = get_fred_series(FRED_SERIES, start - timedelta(days=30))

    local = bar_starts.tz_convert("America/New_York")
    sessions = sorted({day for day in local.date if day <= today})[-TEST_SESSIONS:]
    origins = bar_starts[np.isin(local.date, sessions) & local.hour.isin(ORIGIN_HOURS)]

    rows = []
    for origin in origins:
        future = bar_starts[bar_starts >= origin][:HORIZON]
        for symbol in UNIVERSE:
            symbol_bars = bars.loc[symbol]
            timestamps = pd.DatetimeIndex(symbol_bars.index)
            # The live context: HISTORY_DAYS of bars, all before the origin.
            in_context = (timestamps < origin) & (
                timestamps >= origin - timedelta(days=HISTORY_DAYS)
            )
            context = timestamps[in_context]
            closes = symbol_bars["close"].to_numpy()[in_context]
            actuals = symbol_bars["close"].reindex(future).to_numpy()
            if len(future) < HORIZON or np.isnan(actuals).any():
                continue  # the outcome is not known yet (or a bar is missing)
            if len(closes) <= HORIZON:
                continue  # too short for the baselines (only at the start of the data)
            forecast = forecast_prices(
                forecaster,
                closes,
                HORIZON,
                past=align_to_bars(fred, context),
                known=known_covariates(
                    pd.DatetimeIndex(context.append(future)),
                    early_closes,
                    before_holidays,
                ),
            )
            for row in score_forecast(forecast, closes, actuals):
                rows.append({"origin": origin, "symbol": symbol} | row)
    return pd.DataFrame(rows)


def frozen(records: pd.DataFrame, computed_on: date) -> dict[str, Any]:
    """The tables the script prints, as JSON-ready rows, with the run's date and size."""
    p_up = calibration_table(records[records["step"] == HORIZON])
    return {
        "computed_on": computed_on.isoformat(),
        "origins": int(records["origin"].nunique()),
        "forecasts": len(records) // HORIZON,
        "by_step": summarize(records, "step").reset_index().to_dict("records"),
        "by_symbol": summarize(records, "symbol").reset_index().to_dict("records"),
        "p_up": p_up.rename_axis("band").reset_index().to_dict("records"),
    }


if __name__ == "__main__":
    import sys
    import time

    from kelly.data.market_data import make_data_client
    from kelly.execution.broker import make_client
    from kelly.forecast.timestral import load_forecaster
    from kelly.settings import Settings

    settings = Settings()
    began = time.monotonic()
    today = datetime.now(ZoneInfo("America/New_York")).date()
    records = run_backtest(
        make_client(settings), make_data_client(settings), load_forecaster(), today
    )
    if "--json" in sys.argv:
        RESULTS_FILE.write_text(json.dumps(frozen(records, today), indent=1) + "\n")
        print(f"Written to {RESULTS_FILE}\n")
    print(
        f"{records['origin'].nunique()} origins, {len(records) // HORIZON} forecasts, "
        f"{time.monotonic() - began:.0f} s\n"
    )
    print("CRPS in bps of the price (lower is better); MASE (lower is better);")
    print("in80: share of outcomes inside the 80% range (should be about 0.80)\n")
    print("Per symbol, all steps:")
    print(summarize(records, "symbol").to_string(float_format="{:.3f}".format))
    print("\nPer step ahead, all symbols:")
    print(summarize(records, "step").to_string(float_format="{:.3f}".format))
    print(f"\nCalibration of p_up at the horizon ({HORIZON} bars):")
    at_horizon = records[records["step"] == HORIZON]
    print(calibration_table(at_horizon).to_string(float_format="{:.3f}".format))
