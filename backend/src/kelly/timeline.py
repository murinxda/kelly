"""Kelly's cycles for the dashboard (D-044): the list to draw the timeline and Kelly's
equity curve, and one cycle in full to see how it decided. The journal's models are
reused whole."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import Engine
from sqlalchemy.orm import selectinload
from sqlmodel import Session, col, select

from kelly.journal import Cycle, Decision, Fill, TradeOrder, load_cycle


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


def list_cycles(engine: Engine, limit: int) -> list[CycleSummary]:
    """The last `limit` cycles, newest first, whatever their status."""
    with Session(engine) as session:
        cycles = session.exec(
            select(Cycle)
            .order_by(col(Cycle.id).desc())
            .limit(limit)
            # Load the decisions now: they cannot be loaded once the session is closed.
            .options(selectinload(Cycle.decisions))  # type: ignore[arg-type]
        ).all()
    return [
        CycleSummary(
            id=c.id,
            started_at=c.started_at,
            finished_at=c.finished_at,
            status=c.status,
            error=c.error,
            equity=c.inputs.get("equity"),
            spy=c.inputs.get("signals", {}).get("SPY", {}).get("price"),
            **exposure(c.inputs),
            decisions=c.decisions,
        )
        for c in cycles
        if c.id is not None
    ]


def exposure(inputs: dict[str, Any]) -> dict[str, float | None]:
    """Gross and net exposure from the positions and equity a cycle recorded."""
    equity = inputs.get("equity")
    positions = inputs.get("positions")
    if not equity or positions is None:
        return {"gross": None, "net": None}
    # market_value is signed: negative for a short.
    weights = [p["market_value"] / equity for p in positions]
    return {"gross": sum(abs(w) for w in weights), "net": sum(weights)}


def read_cycle(engine: Engine, cycle_id: int) -> CycleDetail:
    """One cycle in full. Raises LookupError if the journal has no such cycle."""
    cycle = load_cycle(engine, cycle_id)
    return CycleDetail(
        cycle=cycle,
        decisions=cycle.decisions,
        orders=[OrderWithFills(order=o, fills=o.fills) for o in cycle.orders],
    )
