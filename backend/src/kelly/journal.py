"""Journal: every cycle saved in full, so any decision can be audited and replayed.

One cycle has many decisions (one per symbol) and many orders; one order has fills.
Snapshots that change shape as Kelly grows (inputs, LLM output) are stored as JSON.
Prices are exact decimals with 4 places (fills can be sub-penny); quantities are whole
shares (D-021).
"""

from collections.abc import Collection, Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pandas as pd
from sqlalchemy import JSON, Column, DateTime, Dialect, Engine, TypeDecorator, event
from sqlalchemy.orm import selectinload
from sqlmodel import Field, Relationship, Session, SQLModel, col, create_engine, select

from kelly.agent.decision import TargetPosition
from kelly.risk.engine import deadline


class UTCDateTime(TypeDecorator[datetime]):
    """Dates stored in UTC and read back with their time zone. SQLite drops the time zone,
    Postgres keeps it: this gives the same answer on both."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError(f"naive datetime {value}: the journal needs a time zone")
        return value.astimezone(UTC)

    def process_result_value(
        self, value: datetime | None, dialect: Dialect
    ) -> datetime | None:
        if value is None:
            return None
        # SQLite gives back the UTC value without its time zone; Postgres gives it in the
        # connection's time zone (Paris, if the server is set so). Both come back in UTC.
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class Cycle(SQLModel, table=True):
    """One run of the pipeline: what Kelly saw, what it asked the LLM, what came back."""

    id: int | None = Field(default=None, primary_key=True)
    started_at: datetime = Field(sa_type=UTCDateTime)
    finished_at: datetime | None = Field(default=None, sa_type=UTCDateTime)
    status: str  # running, done, dry_run, failed or failed_after_orders
    error: str | None = None
    # Forecasts, signals and portfolio as Kelly saw them.
    inputs: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    prompt: str | None = None
    llm_output: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    decisions: list["Decision"] = Relationship()
    orders: list["TradeOrder"] = Relationship()


class Decision(TargetPosition, table=True):
    """The LLM's proposal for one symbol (its fields come from TargetPosition), and what
    the risk engine kept of it."""

    id: int | None = Field(default=None, primary_key=True)
    cycle_id: int | None = Field(default=None, foreign_key="cycle.id", index=True)
    approved_size: float | None = None  # after the risk engine
    # The side the risk engine kept: it differs from `direction` when it holds a position
    # the LLM proposed to close (market closed) or refuses one (no edge, stop too wide).
    approved_direction: str | None = None
    risk_note: str | None = None  # why the risk engine changed it, if it did
    # When the position's horizon passes: set at its opening, kept while it is (D-027).
    expires_at: datetime | None = Field(default=None, sa_type=UTCDateTime)


class TradeOrder(SQLModel, table=True):
    """One order sent to Alpaca. `client_order_id` is unique: a retried cycle cannot send
    the same order twice. Not called `order`: that is an SQL keyword."""

    __tablename__ = "trade_order"

    id: int | None = Field(default=None, primary_key=True)
    cycle_id: int | None = Field(default=None, foreign_key="cycle.id", index=True)
    client_order_id: str = Field(unique=True)
    symbol: str
    side: str  # buy or sell
    qty: int  # whole shares
    # None for a market order: a close sent with no usable quote (D-034).
    limit_price: Decimal | None = Field(default=None, max_digits=12, decimal_places=4)
    alpaca_id: str | None = None
    status: str  # Alpaca's order status
    fills: list["Fill"] = Relationship()


class Fill(SQLModel, table=True):
    """One execution of an order. An IOC order can fill partly, so the unfilled quantity
    is the order's qty minus its fills."""

    id: int | None = Field(default=None, primary_key=True)
    trade_order_id: int | None = Field(
        default=None, foreign_key="trade_order.id", index=True
    )
    filled_at: datetime = Field(sa_type=UTCDateTime)
    qty: int  # whole shares
    price: Decimal = Field(max_digits=12, decimal_places=4)


# A trailing stop that filled at Alpaca between cycles (D-055) is journaled as an order of
# the cycle that found it, with this prefix before its Alpaca id: Kelly's own trades start
# with "kelly-".
STOP_PREFIX = "stop-"


def is_stop(order: TradeOrder) -> bool:
    """Whether the order is a trailing stop that filled at Alpaca, not a trade Kelly sent."""
    return order.client_order_id.startswith(STOP_PREFIX)


def journaled(engine: Engine, client_order_ids: Collection[str]) -> set[str]:
    """The ids among `client_order_ids` the journal already has."""
    if not client_order_ids:
        return set()
    with Session(engine) as session:
        found = session.exec(
            select(TradeOrder.client_order_id).where(
                col(TradeOrder.client_order_id).in_(client_order_ids)
            )
        ).all()
    return set(found)


def stop_orders(engine: Engine) -> list[TradeOrder]:
    """Every stop fill journaled, whichever cycle found it, with its fills."""
    with Session(engine) as session:
        orders = session.exec(
            select(TradeOrder)
            .where(col(TradeOrder.client_order_id).startswith(STOP_PREFIX))
            .options(selectinload(TradeOrder.fills))  # type: ignore[arg-type]
        ).all()
    return list(orders)


def make_engine(database_url: str) -> Engine:
    """Connect to the database and create any missing table.

    SQLite locally (the default `DATABASE_URL`), a managed Postgres in production (D-041):
    `postgresql+psycopg://...?sslmode=require`. A managed Postgres closes idle connections
    (Neon's free plan suspends the database after a few idle minutes): each connection is
    checked before use and replaced if it died, instead of failing the next cycle.
    """
    engine = create_engine(database_url, pool_pre_ping=True)
    if engine.dialect.name == "sqlite":
        event.listen(engine, "connect", enable_foreign_keys)
    SQLModel.metadata.create_all(engine)
    return engine


def enable_foreign_keys(dbapi_connection: Any, _: Any) -> None:
    """SQLite ignores foreign keys unless asked: check them, like Postgres does."""
    dbapi_connection.execute("PRAGMA foreign_keys=ON")


def save_cycle(engine: Engine, cycle: Cycle) -> int:
    """Save a cycle with its decisions, orders and fills, in one transaction; return its id.

    The cycle stays usable afterwards (`cycle.orders`, ...): objects are not expired at
    commit, otherwise reading them once the session is closed would fail.
    """
    with Session(engine, expire_on_commit=False) as session:
        session.add(cycle)
        session.commit()
        assert cycle.id is not None
        return cycle.id


def load_cycle(engine: Engine, cycle_id: int) -> Cycle:
    """Read a cycle back with its decisions, orders and fills."""
    with Session(engine) as session:
        cycle = session.get(
            Cycle,
            cycle_id,
            # Load the children now: they cannot be loaded once the session is closed.
            options=[
                selectinload(Cycle.decisions),  # type: ignore[arg-type]
                selectinload(Cycle.orders).selectinload(TradeOrder.fills),  # type: ignore[arg-type]
            ],
        )
    if cycle is None:
        raise LookupError(f"no cycle {cycle_id} in the journal")
    return cycle


def latest_theses(engine: Engine) -> dict[str, Decision]:
    """Per symbol, the thesis Kelly holds now: its long or short in the last completed cycle.

    One cycle is enough: every completed cycle has a decision for every symbol (Targets), so
    keeping a position means asking for it again, with its thesis, and flat closes it. A
    cycle that failed before any order went out does not count; one that failed after
    some did counts, since the positions now follow its decisions, at least in part.
    """
    cycles = recent_cycles(engine, 1)
    if not cycles:
        return {}
    return {d.symbol: d for d in cycles[0].decisions if d.direction != "flat"}


def recent_cycles(engine: Engine, count: int) -> list[Cycle]:
    """The last `count` cycles whose decisions acted (done, or failed after orders went
    out), newest first, with their decisions."""
    with Session(engine) as session:
        cycles = session.exec(
            select(Cycle)
            .where(col(Cycle.status).in_(["done", "failed_after_orders"]))
            .order_by(col(Cycle.started_at).desc())
            .limit(count)
            .options(selectinload(Cycle.decisions))  # type: ignore[arg-type]
        ).all()
    return list(cycles)


def expired_symbols(
    theses: Mapping[str, Decision], now: datetime, held: Collection[str]
) -> set[str]:
    """The symbols whose thesis is past its deadline: to stay, they must re-qualify (D-027).

    A thesis with no deadline counts as expired, rather than as never expiring; so does a
    position in `held` with no thesis at all (a close that did not fill, or held while the
    market was closed): it has lost its reason to exist.
    """
    past = {
        symbol
        for symbol, thesis in theses.items()
        if thesis.expires_at is None or now >= thesis.expires_at
    }
    return past | (set(held) - set(theses))


def set_deadline(
    decision: Decision,
    thesis: Decision | None,
    weight: float,
    expired: bool,
    started_at: datetime,
    session_starts: pd.DatetimeIndex,
) -> None:
    """Give a decision its deadline (D-027).

    `thesis` is the symbol's latest thesis in the journal, and `weight` the signed weight
    Kelly holds now (from the broker). Keeping a position on the same side carries its
    deadline; an opening, a flip, or a position past its deadline that re-qualified gets a
    new one, from this cycle and its horizon. The journal records proposals, not fills:
    a thesis the risk engine refused has no position behind it, so `weight` decides
    whether there is a position to keep, not the thesis.
    """
    side = 1 if decision.direction == "long" else -1
    if decision.direction == "flat":
        decision.expires_at = None
    elif (
        weight * side > 0
        and thesis is not None
        and thesis.direction == decision.direction
        and thesis.expires_at is not None
        and not expired
    ):
        decision.expires_at = thesis.expires_at
    else:
        assert decision.horizon_hours is not None  # a long or short has one (Targets)
        decision.expires_at = deadline(
            started_at, decision.horizon_hours, session_starts
        )


def latest_cycle_id(engine: Engine) -> int:
    """The id of the last cycle started, whatever its status."""
    with Session(engine) as session:
        cycle_id = session.exec(select(Cycle.id).order_by(col(Cycle.id).desc())).first()
    if cycle_id is None:
        raise LookupError("the journal has no cycle yet")
    return cycle_id


def change_text(
    direction: str, size: float, approved_direction: str, approved_size: float
) -> str:
    """What was proposed and what the risk engine kept: `flat 0.0% -> short 3.2%`."""
    return f"{direction:<5} {size:6.1%} -> {approved_direction:<5} {approved_size:6.1%}"


def decision_change(d: Decision) -> str:
    """A decision's proposal and what the risk engine kept. A row saved before
    `approved_direction` existed reads the proposed direction instead."""
    return change_text(
        d.direction,
        d.size,
        d.approved_direction or d.direction,
        d.approved_size or 0.0,
    )


def cycle_text(cycle: Cycle) -> str:
    """One cycle in full, as text: to debug a cycle without writing SQL.

    Inputs, prompt, each submission with the risk engine's verdict, the decisions with
    their thesis and notes, then the orders and their fills. A cycle that failed early has
    only part of it: what is missing is left out.
    """
    lines = [
        f"Cycle {cycle.id}: {cycle.status}, started {cycle.started_at:%Y-%m-%d %H:%M:%S} UTC"
    ]
    if cycle.finished_at is not None:
        seconds = (cycle.finished_at - cycle.started_at).total_seconds()
        lines[0] += f", {seconds:.0f} s"
    if cycle.error:
        lines.append(f"Error: {cycle.error}")

    inputs = cycle.inputs
    if inputs:
        market = "open" if inputs.get("market_open") else "closed"
        expired = ", ".join(inputs.get("expired", [])) or "none"
        lines += [
            "",
            f"== Inputs: equity {inputs.get('equity', 0):.2f}, market {market}, expired: {expired}",
        ]
        for p in inputs.get("positions", []):
            lines.append(
                f"  position {p['symbol']} {p['qty']:g} shares, {p['market_value']:.2f}"
            )
        lines.append(
            f"  {'symbol':<6} {'price':>9} {'p_up':>6} {'median':>8} {'range':>7}"
        )
        for symbol, s in inputs.get("signals", {}).items():
            lines.append(
                f"  {symbol:<6} {s['price']:>9.2f} {s['p_up']:>6.3f}"
                f" {s['median_return']:>+8.2%} {s['range_width']:>7.2%}"
            )

    if cycle.prompt:
        lines += ["", "== Prompt", cycle.prompt]
    submissions = (cycle.llm_output or {}).get("submissions", [])
    for i, submission in enumerate(submissions, 1):
        lines += ["", f"== Submission {i}: proposed -> approved by the risk engine"]
        # The verdict holds the side the risk engine kept; the proposal is the target.
        proposed = {t["symbol"]: t for t in submission.get("targets", [])}
        for v in submission["verdicts"]:
            asked = proposed.get(v["symbol"], v)
            change = change_text(
                asked["direction"], v["size"], v["direction"], v["approved_size"]
            )
            lines.append(
                f"  {v['symbol']:<5} {change}  {'; '.join(v['notes'])}".rstrip()
            )

    if cycle.decisions:
        lines += ["", "== Decisions"]
    for d in cycle.decisions:
        line = f"  {d.symbol:<5} {decision_change(d)}"
        if d.direction != "flat":
            line += (
                f", confidence {d.confidence:.2f}, horizon {d.horizon_hours} h,"
                f" stop {d.invalidation}, target {d.target}"
            )
            if d.expires_at is not None:
                line += f", expires {d.expires_at:%Y-%m-%d %H:%M} UTC"
        lines.append(line)
        if d.thesis:
            lines.append(f"        thesis: {d.thesis}")
        lines.append(f"        rationale: {d.rationale}")
        if d.risk_note:
            lines.append(f"        notes: {d.risk_note}")

    if cycle.orders:
        lines += ["", "== Orders"]
    for o in cycle.orders:
        limit = f"limit {o.limit_price}" if o.limit_price is not None else "market"
        lines.append(
            f"  {o.client_order_id}: {o.side} {o.qty} {o.symbol}, {limit}, {o.status}"
        )
        for f in o.fills:
            lines.append(
                f"        filled {f.qty} at {f.price}, {f.filled_at:%H:%M:%S} UTC"
            )
    return "\n".join(lines)


if __name__ == "__main__":
    import argparse

    from kelly.settings import get_settings

    parser = argparse.ArgumentParser(description="Print one cycle of the journal.")
    parser.add_argument("cycle_id", nargs="?", type=int, help="default: the last cycle")
    args = parser.parse_args()
    engine = make_engine(get_settings().database_url)
    print(cycle_text(load_cycle(engine, args.cycle_id or latest_cycle_id(engine))))
