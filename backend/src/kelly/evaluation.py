"""The evaluation page's numbers (D-051, D-052, D-053), computed from the journal on each
call: the live calibration, the rationale check and the exposure-adjusted return. The
same functions as the scripts, gathered into one response, with the backtest's last
results (D-028), read from the file it froze them in."""

from collections.abc import Callable
from datetime import date
from pathlib import Path

import pandas as pd
from pydantic import BaseModel
from sqlalchemy import Engine

from kelly.backtest import RESULTS_FILE
from kelly.benchmark import Segment, compound, segments, traded_cycles
from kelly.calibration import (
    forecast_points,
    kept_cycles,
    p_up_table,
    score_points,
    summarize,
)
from kelly.rationale_check import Unsupported, check_cycles, checked_cycles

# The closes of some symbols' bars, indexed by (symbol, bar start in UTC): Alpaca's in
# the API, a fake in tests.
Closes = Callable[[tuple[str, ...], pd.DatetimeIndex], pd.Series]


class StepScores(BaseModel):
    """Live calibration at one hour ahead (calibration.summarize's columns)."""

    step: int
    count: int
    in50: float
    in80: float
    in90: float
    crps_bps: float
    median_error_bps: float
    random_walk_error_bps: float


class PUpBand(BaseModel):
    band: str
    count: int
    mean_p_up: float
    share_up: float


class LiveCalibration(BaseModel):
    cycles: int
    points: int  # forecast points kept
    scored: int  # of which the close is known
    by_step: list[StepScores]
    p_up: list[PUpBand]  # at the horizon; empty until a point reaches it


class RationaleCheck(BaseModel):
    cycles: int
    checked: int  # cited numbers looked up
    unsupported: list[Unsupported]


class ExposureAdjusted(BaseModel):
    segments: list[Segment]
    kelly: float  # compounded over the segments
    benchmark: float
    spy: float


class BacktestScores(BaseModel):
    """The backtest's mean scores for one step ahead or one symbol (D-028): CRPS in basis
    points, MASE, and the share inside the 80% range, for Timestral and its baselines."""

    crps_timestral: float
    crps_empirical: float
    mase_timestral: float
    mase_random_walk: float
    mase_seasonal: float
    in80_timestral: float
    in80_empirical: float


class BacktestStep(BacktestScores):
    step: int


class BacktestSymbol(BacktestScores):
    symbol: str


class Backtest(BaseModel):
    computed_on: date
    origins: int
    forecasts: int
    by_step: list[BacktestStep]
    by_symbol: list[BacktestSymbol]
    p_up: list[PUpBand]


def frozen_backtest(path: Path = RESULTS_FILE) -> Backtest | None:
    """The backtest's last results, or None if it was never frozen."""
    if not path.exists():
        return None
    return Backtest.model_validate_json(path.read_text())


class Evaluation(BaseModel):
    backtest: Backtest | None
    calibration: LiveCalibration
    rationale: RationaleCheck
    exposure_adjusted: ExposureAdjusted


def live_calibration(engine: Engine, closes: Closes) -> LiveCalibration:
    cycles = kept_cycles(engine)
    points = forecast_points(cycles)
    if points.empty:
        return LiveCalibration(cycles=0, points=0, scored=0, by_step=[], p_up=[])
    bar_starts = pd.DatetimeIndex(sorted(points["time"].unique()))
    scored = score_points(points, closes(tuple(points["symbol"].unique()), bar_starts))
    by_step = summarize(scored, "step").reset_index().to_dict("records")
    p_up = p_up_table(scored).rename_axis("band").reset_index().to_dict("records")
    return LiveCalibration(
        cycles=len(cycles),
        points=len(points),
        scored=len(scored),
        by_step=[StepScores.model_validate(row) for row in by_step],
        p_up=[PUpBand.model_validate(row) for row in p_up],
    )


def read_evaluation(engine: Engine, closes: Closes) -> Evaluation:
    cycles = checked_cycles(engine)
    checked, unsupported = check_cycles(cycles)
    found = segments(traded_cycles(engine))
    return Evaluation(
        backtest=frozen_backtest(),
        calibration=live_calibration(engine, closes),
        rationale=RationaleCheck(
            cycles=len(cycles), checked=checked, unsupported=unsupported
        ),
        exposure_adjusted=ExposureAdjusted(
            segments=found,
            kelly=compound([s.kelly for s in found]),
            benchmark=compound([s.benchmark for s in found]),
            spy=compound([s.spy for s in found]),
        ),
    )
