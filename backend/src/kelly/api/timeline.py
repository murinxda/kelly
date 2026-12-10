"""Kelly's cycles for the dashboard (D-044): the list to draw the timeline and Kelly's
equity curve, and one cycle in full to see how it decided. The journal's models are
reused whole."""

import logging
from datetime import datetime
from typing import Any

import pandas as pd
from pydantic import BaseModel
from sqlalchemy import Engine

from kelly.evaluation.benchmark import live_prices
from kelly.evaluation.calibration import forecast_points
from kelly.evaluation.report import Closes
from kelly.execution.broker import exposure
from kelly.journal.models import Cycle, Decision, Fill, TradeOrder
from kelly.journal.queries import find_cycles, load_cycle

log = logging.getLogger(__name__)


class CycleSummary(BaseModel):
    """One cycle in the list. The inputs, prompt and LLM output stay out: they are the bulk
    of a cycle, and only the cycle's page needs them."""

    id: int
    started_at: datetime
    finished_at: datetime | None
    status: str  # running, done, dry_run, failed or failed_after_orders
    error: str | None
    equity: float | None  # as the cycle saw it; none if it failed before reading it
    spy: float | None  # SPY's price then: the benchmark for Kelly's equity
    # The book as the cycle found it, before trading, as fractions of equity: gross is the
    # sum of absolute positions, net is longs minus shorts (the risk engine's measures).
    gross: float | None
    net: float | None
    decisions: list[Decision]


class OrderWithFills(BaseModel):
    order: TradeOrder
    fills: list[Fill]


class CycleDetail(BaseModel):
    cycle: Cycle  # with its inputs, prompt and the LLM's submissions
    decisions: list[Decision]
    orders: list[OrderWithFills]
    # Per symbol, the real closes of the forecast hours that have closed (bar start, close):
    # what happened, to draw over the forecast fans.
    actuals: dict[str, list[tuple[datetime, float]]] = {}


def list_cycles(engine: Engine, limit: int) -> list[CycleSummary]:
    """The last `limit` cycles, newest first, whatever their status."""
    cycles = find_cycles(engine, newest_first=True, limit=limit, decisions=True)
    return [
        CycleSummary(
            id=c.id,
            started_at=c.started_at,
            finished_at=c.finished_at,
            status=c.status,
            error=c.error,
            equity=c.inputs.get("equity"),
            spy=live_prices(c).get("SPY"),
            **recorded_exposure(c.inputs),
            decisions=c.decisions,
        )
        for c in cycles
        if c.id is not None
    ]


def recorded_exposure(inputs: dict[str, Any]) -> dict[str, float | None]:
    """Gross and net exposure from the positions and equity a cycle recorded."""
    equity = inputs.get("equity")
    positions = inputs.get("positions")
    if not equity or positions is None:
        return {"gross": None, "net": None}
    # Only the market values: a record is read as saved, never validated again.
    gross, net = exposure(p["market_value"] / equity for p in positions)
    return {"gross": gross, "net": net}


def read_cycle(
    engine: Engine, cycle_id: int, closes: Closes | None = None
) -> CycleDetail:
    """One cycle in full, with the real closes of its forecast hours if `closes` is given.
    Raises LookupError if the journal has no such cycle."""
    cycle = load_cycle(engine, cycle_id)
    return CycleDetail(
        cycle=cycle,
        decisions=cycle.decisions,
        orders=[OrderWithFills(order=o, fills=o.fills) for o in cycle.orders],
        actuals=actual_closes(cycle, closes) if closes else {},
    )


def actual_closes(
    cycle: Cycle, closes: Closes
) -> dict[str, list[tuple[datetime, float]]]:
    """The closes of the hours the cycle forecast, per symbol, for those already known. A
    failed call to the data source leaves them out: the page still shows the cycle."""
    if not cycle.inputs.get("forecasts"):  # before D-046, or failed before forecasting
        return {}
    points = forecast_points([cycle])
    if points.empty:
        return {}
    bar_starts = pd.DatetimeIndex(sorted(points["time"].unique()))
    try:
        known = closes(tuple(points["symbol"].unique()), bar_starts)
    except Exception:
        log.exception("closes of cycle %s's forecast hours not available", cycle.id)
        return {}
    actuals: dict[str, list[tuple[datetime, float]]] = {}
    for symbol, time in zip(points["symbol"], points["time"], strict=True):
        if (symbol, time) in known.index:
            actuals.setdefault(symbol, []).append(
                (time.to_pydatetime(), float(known[(symbol, time)]))
            )
    return actuals
