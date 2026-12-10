"""The evaluation page's numbers (D-051, D-052, D-053), computed from the journal on each
call: the live calibration, the rationale check, the exposure-adjusted return and how
often the stops were hit (D-025, D-055). The
same functions as the scripts, gathered into one response, with the backtest's last
results (D-028), read from the file it froze them in."""

from datetime import date
from pathlib import Path

import pandas as pd
from pydantic import BaseModel
from sqlalchemy import Engine

from kelly.backtest import RESULTS_FILE
from kelly.benchmark import Closes, Segment, compound, segments, traded_cycles
from kelly.calibration import (
    forecast_points,
    kept_cycles,
    p_up_table,
    score_points,
    summarize,
)
from kelly.journal import Cycle, TradeOrder, is_stop, stop_orders
from kelly.rationale_check import Unsupported, check_cycles, checked_cycles


def remembered(fetch: Closes) -> Closes:
    """`fetch`, asked only for the closes it has not given yet. A closed bar's close does
    not change, so the API keeps each one for as long as it runs: the public pages ask the
    data source once per bar, not once per visit, and the worker's rate limit (same key)
    is left alone. The closes stay as first fetched, even if a dividend later adjusts
    Alpaca's past prices a little."""
    known: dict[tuple[str, pd.Timestamp], float] = {}

    def closes(symbols: tuple[str, ...], bar_starts: pd.DatetimeIndex) -> pd.Series:
        wanted = [(s, t) for s in symbols for t in bar_starts]
        missing = [k for k in wanted if k not in known]
        if missing:
            fetched = fetch(
                tuple(sorted({s for s, _ in missing})),
                pd.DatetimeIndex(sorted({t for _, t in missing})),
            )
            known.update(zip(fetched.index, fetched.astype(float), strict=True))
        found = [k for k in wanted if k in known]
        if not found:
            return pd.Series(dtype=float)
        return pd.Series(
            [known[k] for k in found], index=pd.MultiIndex.from_tuples(found)
        )

    return closes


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


class StopsHit(BaseModel):
    """How often a stop closed a position (D-025 expects about 1 in 5 from the noise
    alone): the stops that filled, against the positions Kelly opened."""

    stops: int
    openings: int  # a flip counts as one


def stops_hit(cycles: list[Cycle], stops: list[TradeOrder]) -> StopsHit:
    """Openings from each traded cycle's book and fills: a symbol held flat or on the
    other side when it read the book, and held after its trades. Stops from the journal."""
    openings = 0
    for cycle in cycles:
        held: dict[str, float] = {}
        for p in cycle.inputs.get("positions") or []:
            held[p["symbol"]] = (
                abs(p["qty"]) if p["market_value"] > 0 else -abs(p["qty"])
            )
        after = dict(held)
        for order in (o for o in cycle.orders if not is_stop(o)):
            sign = 1 if order.side == "buy" else -1
            after[order.symbol] = after.get(order.symbol, 0.0) + sign * sum(
                f.qty for f in order.fills
            )
        openings += sum(
            1 for s, qty in after.items() if qty and qty * held.get(s, 0.0) <= 0
        )
    return StopsHit(stops=sum(1 for o in stops if o.fills), openings=openings)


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
    stops_hit: StopsHit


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
    traded, stops = traded_cycles(engine), stop_orders(engine)
    found = segments(traded, stops, closes)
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
        stops_hit=stops_hit(traded, stops),
    )
