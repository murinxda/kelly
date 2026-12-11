"""Does the earnings flag make Timestral's forecasts better? The backtest with and without
it (D-061).

On the 6 stocks, over the last 250 sessions, one origin a day at 15:00 New York: its 7
bars ahead run through the night into the next session, where results released after
the close move the price. Three runs, the same origins:
- base: no earnings flag;
- flag: the flag on each stock's reaction sessions (D-060);
- placebo: the flag two weeks late, on the wrong sessions. A new column moves Timestral's
  quantiles whatever it holds: if the placebo helps as much, the gain is not the dates.
  Forecast only near real earnings, the only place the rule looks at it.

Scores are paired by (origin, symbol, step); a difference gets a 95% interval from a
bootstrap by day. The rule to keep the flag live was set before the first run.

Run from `backend/`: `uv run python -m kelly.experiments.earnings.ablation [--csv PATH]`
(about 40 minutes of Timestral; `--csv` keeps the paired scores).
"""

import json
import sys
from collections.abc import Callable
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
from pydantic import BaseModel

from kelly.data.market_data import make_data_client
from kelly.evaluation.backtest import run_backtest
from kelly.execution.broker import make_client
from kelly.experiments.earnings.dates import EARNINGS_REACTIONS, earnings_day
from kelly.forecast.pipeline import HORIZON
from kelly.settings import NEW_YORK, get_settings

STOCKS = tuple(EARNINGS_REACTIONS)
SESSIONS = 250  # about a year: about 4 releases per stock
ORIGIN_HOURS = (15,)  # the bars ahead cross the night, where most reactions land
PLACEBO_SHIFT = timedelta(days=14)  # two weeks: the same weekday, the wrong session
DRAWS = 2000


def touches(reactions: set[date], future: pd.DatetimeIndex) -> bool:
    """Whether a forecast's bars ahead reach a reaction session."""
    return any(day in reactions for day in future.tz_convert(NEW_YORK).date)


class Interval(BaseModel):
    mean: float
    low: float  # 95% interval
    high: float


def bootstrap(
    values: pd.Series, days: pd.Series, draws: int = DRAWS, seed: int = 0
) -> Interval:
    """The mean of `values` and its 95% interval, the days drawn with replacement (each
    with all its rows: a day's symbols and steps move together)."""
    per_day = values.groupby(days).agg(["sum", "count"])
    picks = np.random.default_rng(seed).integers(0, len(per_day), (draws, len(per_day)))
    sums = per_day["sum"].to_numpy()[picks].sum(axis=1)
    counts = per_day["count"].to_numpy()[picks].sum(axis=1)
    low, high = np.quantile(sums / counts, [0.025, 0.975])
    return Interval(mean=float(values.mean()), low=float(low), high=float(high))


def paired(runs: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """One row per (origin, symbol, step) of the base: each run's CRPS and coverage (the
    placebo's only near earnings, missing elsewhere)."""
    keys = ["origin", "symbol", "step"]
    table = runs["base"][keys]
    for name, run in runs.items():
        renamed = run[[*keys, "crps_timestral", "in80_timestral"]].rename(
            columns={"crps_timestral": f"crps_{name}", "in80_timestral": f"in80_{name}"}
        )
        table = table.merge(renamed, on=keys, how="left", validate="one_to_one")
    return table


class Report(BaseModel):
    forecasts: int
    days: int
    near_earnings: int  # forecasts whose bars ahead reach a reaction session
    releases: int  # (stock, reaction session) pairs they cover
    crps_bps: dict[str, float]  # all forecasts, per run (the placebo: near earnings)
    in80_near_earnings: dict[str, float]  # coverage of the 80% range near earnings
    flag_minus_base_near: Interval  # CRPS in bps, paired: below 0 is better
    flag_minus_base_all: Interval
    placebo_minus_base_near: Interval


def report(table: pd.DataFrame, near: pd.Series, releases: int) -> Report:
    days = pd.to_datetime(table["origin"], utc=True).dt.tz_convert(NEW_YORK).dt.date
    close = table[near]

    def difference(run: str, rows: pd.DataFrame) -> Interval:
        values = (rows[f"crps_{run}"] - rows["crps_base"]) * 10_000
        return bootstrap(values, days[rows.index])

    return Report(
        forecasts=len(table) // HORIZON,
        days=int(days.nunique()),
        near_earnings=len(close) // HORIZON,
        releases=releases,
        crps_bps={
            "base": float(table["crps_base"].mean() * 10_000),
            "flag": float(table["crps_flag"].mean() * 10_000),
            "base_near": float(close["crps_base"].mean() * 10_000),
            "flag_near": float(close["crps_flag"].mean() * 10_000),
            "placebo_near": float(close["crps_placebo"].mean() * 10_000),
        },
        in80_near_earnings={
            run: float(close[f"in80_{run}"].mean())
            for run in ("base", "flag", "placebo")
        },
        flag_minus_base_near=difference("flag", close),
        flag_minus_base_all=difference("flag", table),
        placebo_minus_base_near=difference("placebo", close),
    )


def verdict(report: Report) -> dict[str, bool]:
    """The rule of D-061, set before the first run."""
    placebo = report.placebo_minus_base_near
    checks = {
        "helps_near_earnings": report.flag_minus_base_near.high < 0,
        "no_harm_elsewhere": report.flag_minus_base_all.low <= 0,
        "placebo_does_not": placebo.low <= 0 <= placebo.high,
    }
    return checks | {"keep_live": all(checks.values())}


def flag_on(
    reactions: dict[str, set[date]],
) -> Callable[[str, pd.DatetimeIndex], pd.DataFrame]:
    """The backtest's extra known-future covariate: each stock's flag on these days."""
    return lambda symbol, bars: earnings_day(reactions[symbol], bars)


def run(today: date) -> tuple[pd.DataFrame, pd.Series, int]:
    """The three backtests, paired; which rows are near earnings; how many releases."""
    from kelly.forecast.timestral import load_forecaster  # loads torch: only to run

    settings = get_settings()
    trading, data = make_client(settings), make_data_client(settings)
    forecaster = load_forecaster()
    placebo = {
        s: {d + PLACEBO_SHIFT for d in days} for s, days in EARNINGS_REACTIONS.items()
    }
    near: set[tuple[str, pd.Timestamp]] = set()
    releases: set[tuple[str, date]] = set()

    def note(symbol: str, future: pd.DatetimeIndex) -> bool:
        """Forecasts all; notes those near earnings."""
        if touches(EARNINGS_REACTIONS[symbol], future):
            near.add((symbol, future[0]))
            for day in future.tz_convert(NEW_YORK).date:
                if day in EARNINGS_REACTIONS[symbol]:
                    releases.add((symbol, day))
        return True

    def only_near(symbol: str, future: pd.DatetimeIndex) -> bool:
        return touches(EARNINGS_REACTIONS[symbol], future)

    options = {
        "base": (None, None),
        "flag": (flag_on(EARNINGS_REACTIONS), note),
        "placebo": (flag_on(placebo), only_near),
    }
    runs = {}
    for name, (extra_known, keep) in options.items():
        print(f"{name}...", flush=True)
        runs[name] = run_backtest(
            trading, data, forecaster, today,
            symbols=STOCKS, sessions=SESSIONS, extra_known=extra_known,
            origin_hours=ORIGIN_HOURS, keep=keep,
        )  # fmt: skip
    table = paired(runs)
    origins = pd.to_datetime(table["origin"], utc=True)
    is_near = pd.Series(
        [(s, o) in near for s, o in zip(table["symbol"], origins, strict=True)],
        index=table.index,
    )
    return table, is_near, len(releases)


def main() -> None:
    table, near, releases = run(datetime.now(NEW_YORK).date())
    if "--csv" in sys.argv:
        table.assign(near=near).to_csv(sys.argv[sys.argv.index("--csv") + 1])
    result = report(table, near, releases)
    print(result.model_dump_json(indent=1))
    print("Rule (D-061):", json.dumps(verdict(result)))


if __name__ == "__main__":
    main()
