"""Live calibration: the forecasts Kelly actually saw, kept by the journal (D-046), against
the closes that followed.

The backtest (D-028) replays Timestral on past data; this checks the live forecasts
themselves, cycle after cycle. For each kept forecast point (cycle, symbol, hour ahead):
- coverage of its 50%, 80% and 90% ranges (should be about 0.50, 0.80 and 0.90);
- CRPS from the 7 kept quantiles, and the median's absolute error against the random
  walk's (the last close), all in basis points of the last close;
- at the horizon, p_up in the risk engine's bands against how often the price ended above
  the live price the signals used (as in the backtest's calibration table).
Run: `uv run python -m kelly.evaluation.calibration` (reads DATABASE_URL's journal and Alpaca's bars).
"""

from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import Engine
from sqlmodel import Session, col, select

from kelly.evaluation.backtest import calibration_table, quantile_crps
from kelly.forecast.pipeline import HORIZON, RECORDED_QUANTILES
from kelly.journal import Cycle

# The journal's names for the kept quantiles: q05 for 0.05... (pipeline.forecast_record).
QUANTILES = {f"q{round(level * 100):02d}": level for level in RECORDED_QUANTILES}
RANGES = {"in50": ("q25", "q75"), "in80": ("q10", "q90"), "in90": ("q05", "q95")}


def kept_cycles(engine: Engine) -> list[Cycle]:
    """Every cycle that kept its forecasts, oldest first. Dry runs count: their forecast
    is the one a real cycle would have made."""
    with Session(engine) as session:
        cycles = session.exec(select(Cycle).order_by(col(Cycle.started_at))).all()
    return [c for c in cycles if c.inputs.get("forecasts")]


def forecast_points(cycles: list[Cycle]) -> pd.DataFrame:
    """One row per (cycle, symbol, hour ahead): the bar's time, its kept quantiles, the
    last close the forecast followed, and the symbol's p_up and live price that cycle."""
    rows: list[dict[str, Any]] = []
    for cycle in cycles:
        signals = cycle.inputs.get("signals", {})
        for symbol, record in cycle.inputs["forecasts"].items():
            last_close = record["closes"][-1][1]
            signal = signals.get(symbol, {})
            for step, point in enumerate(record["forecast"], start=1):
                rows.append(
                    {
                        "cycle": cycle.id,
                        "symbol": symbol,
                        "step": step,
                        "time": pd.Timestamp(point["time"]),
                        "last_close": last_close,
                        "p_up": signal.get("p_up", np.nan),
                        "price": signal.get("price", last_close),
                    }
                    | {name: point[name] for name in QUANTILES}
                )
    return pd.DataFrame(rows)


def score_points(points: pd.DataFrame, closes: pd.Series) -> pd.DataFrame:
    """The points whose bar has closed, with their scores. `closes` is indexed by (symbol,
    bar start in UTC); a point with no close yet (the future, or a missing bar) is left out."""
    keys = pd.MultiIndex.from_arrays([points["symbol"], points["time"]])
    scored = points.assign(actual=closes.reindex(keys).to_numpy())
    scored = scored.dropna(subset=["actual"]).reset_index(drop=True)
    levels = np.array(list(QUANTILES.values()))
    for name, (low, high) in RANGES.items():
        scored[name] = (
            (scored[low] <= scored["actual"]) & (scored["actual"] <= scored[high])
        ).astype(float)
    scored["crps_bps"] = [
        quantile_crps(row[list(QUANTILES)].to_numpy(float), levels, row["actual"])
        / row["last_close"]
        * 10_000
        for _, row in scored.iterrows()
    ]
    scored["median_error_bps"] = (
        (scored["actual"] - scored["q50"]).abs() / scored["last_close"] * 10_000
    )
    scored["random_walk_error_bps"] = (
        (scored["actual"] - scored["last_close"]).abs() / scored["last_close"] * 10_000
    )
    # Against the live price, as p_up was measured from it (D-033).
    scored["went_up"] = (scored["actual"] > scored["price"]).astype(float)
    return scored


SCORES = [
    *RANGES,
    "crps_bps",
    "median_error_bps",
    "random_walk_error_bps",
]


def summarize(scored: pd.DataFrame, by: str) -> pd.DataFrame:
    """How many points and the mean of every score, per `by` (step or symbol)."""
    table = scored.groupby(by)[SCORES].mean()
    table.insert(0, "count", scored.groupby(by).size())
    return table


def p_up_table(scored: pd.DataFrame) -> pd.DataFrame:
    """p_up in the risk engine's bands against how often the price ended above the live
    price, at the horizon only (where p_up is measured)."""
    return calibration_table(scored[scored["step"] == HORIZON].dropna(subset=["p_up"]))


if __name__ == "__main__":
    from kelly.data.market_data import get_hourly_bars, make_data_client
    from kelly.journal import make_engine
    from kelly.settings import get_settings

    settings = get_settings()
    cycles = kept_cycles(make_engine(settings.database_url))
    points = forecast_points(cycles)
    if points.empty:
        raise SystemExit("No cycle has kept its forecasts yet (D-046).")
    bar_starts = pd.DatetimeIndex(sorted(points["time"].unique()))
    bars = get_hourly_bars(
        make_data_client(settings), tuple(points["symbol"].unique()), bar_starts
    )
    scored = score_points(points, bars["close"])
    print(
        f"{len(cycles)} cycles, {len(points)} forecast points, {len(scored)} with their "
        f"close known (cycles {cycles[0].id} to {cycles[-1].id})\n"
    )
    print(
        "in50/in80/in90: share inside the 50/80/90% range (should be 0.50/0.80/0.90);"
    )
    print("CRPS and errors in bps of the last close (lower is better).\n")
    print("Per hour ahead:")
    print(summarize(scored, "step").to_string(float_format="{:.3f}".format))
    print("\nPer symbol:")
    print(summarize(scored, "symbol").to_string(float_format="{:.3f}".format))
    print(f"\np_up at the horizon ({HORIZON} bars) against the live price:")
    table = p_up_table(scored)
    print("none yet" if table.empty else table.to_string(float_format="{:.3f}".format))
