from datetime import UTC, datetime
from typing import Any

import pandas as pd
import pytest

from kelly.evaluation.calibration import (
    SCORES,
    forecast_points,
    kept_cycles,
    p_up_table,
    score_points,
)
from kelly.evaluation.metrics import mean_scores
from kelly.journal.models import Cycle
from kelly.journal.queries import make_engine, save_cycle

T1 = "2026-12-09T15:00:00+00:00"
T2 = "2026-12-09T16:00:00+00:00"


def quantiles(median: float) -> dict[str, float]:
    """A range around `median`: 50% within ±1, 80% within ±2, 90% within ±3."""
    return {
        "q05": median - 3,
        "q10": median - 2,
        "q25": median - 1,
        "q50": median,
        "q75": median + 1,
        "q90": median + 2,
        "q95": median + 3,
    }


def cycle(cycle_id: int, forecasts: bool = True) -> Cycle:
    inputs: dict[str, Any] = {"signals": {"SPY": {"p_up": 0.6, "price": 100.5}}}
    if forecasts:
        inputs["forecasts"] = {
            "SPY": {
                "closes": [["2026-12-09T14:00:00+00:00", 100.0]],
                "forecast": [
                    {"time": T1} | quantiles(100),
                    {"time": T2} | quantiles(101),
                ],
            }
        }
    return Cycle(
        id=cycle_id,
        started_at=datetime(2026, 12, 9, 14, 20, tzinfo=UTC),
        status="done",
        inputs=inputs,
    )


def test_forecast_points_one_row_per_hour_ahead() -> None:
    points = forecast_points([cycle(3)])

    assert list(points["step"]) == [1, 2]
    assert list(points["q50"]) == [100, 101]
    first = points.iloc[0]
    assert (first["cycle"], first["symbol"], first["last_close"]) == (3, "SPY", 100.0)
    assert (first["p_up"], first["price"]) == (0.6, 100.5)
    assert first["time"] == pd.Timestamp(T1)


def test_score_points_coverage_errors_and_unknown_closes() -> None:
    points = forecast_points([cycle(3)])
    # Hour 1 closed at 101.5: outside the 50% range (99 to 101), inside the 80%. Hour 2
    # has not closed yet: left out.
    closes = pd.Series(
        [101.5], index=pd.MultiIndex.from_tuples([("SPY", pd.Timestamp(T1))])
    )

    [row] = score_points(points, closes).to_dict("records")

    assert (row["in50"], row["in80"], row["in90"]) == (0.0, 1.0, 1.0)
    assert row["median_error_bps"] == pytest.approx(150)  # |101.5 - 100| / 100
    assert row["random_walk_error_bps"] == pytest.approx(150)
    assert row["went_up"] == 1.0  # 101.5 above the live price, 100.5
    assert (
        0 < row["crps_bps"] < row["median_error_bps"]
    )  # a range beats its median here


def test_summarize_and_p_up_table() -> None:
    points = forecast_points([cycle(3)])
    closes = pd.Series(
        [100.2, 99.9],
        index=pd.MultiIndex.from_tuples(
            [("SPY", pd.Timestamp(T1)), ("SPY", pd.Timestamp(T2))]
        ),
    )
    scored = score_points(points, closes)

    table = mean_scores(scored, "step", SCORES)
    assert list(table["count"]) == [1, 1]
    assert list(table["in50"]) == [
        1.0,
        0.0,
    ]  # 99.9 is below hour 2's 50% range (100 to 102)
    # p_up is measured at the horizon, 7 hours ahead: none of these points is.
    assert p_up_table(scored).empty


def test_kept_cycles_skips_cycles_without_forecasts() -> None:
    engine = make_engine("sqlite://")
    save_cycle(engine, cycle(1, forecasts=False))
    save_cycle(engine, cycle(2))

    assert [c.id for c in kept_cycles(engine)] == [2]
