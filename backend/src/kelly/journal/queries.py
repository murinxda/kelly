"""Reading and writing the journal: the database connection, a cycle saved and loaded
whole, and the questions the cycle, the API and the evaluation ask of it."""

from collections.abc import Collection
from typing import Any

from sqlalchemy import Engine, event
from sqlalchemy.orm import selectinload
from sqlmodel import Session, SQLModel, col, create_engine, select

from kelly.journal.models import STOP_PREFIX, TRADED, Cycle, Decision, TradeOrder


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


def find_cycles(
    engine: Engine,
    *,
    statuses: Collection[str] | None = None,
    newest_first: bool = False,
    limit: int | None = None,
    decisions: bool = False,
    orders: bool = False,
) -> list[Cycle]:
    """Cycles in the order they started (oldest first unless `newest_first`): all of them,
    or those with one of `statuses`; at most `limit`. Their decisions, and their orders
    with the fills, are loaded now if asked: they cannot be once the session is closed."""
    started = col(Cycle.started_at)
    query = select(Cycle).order_by(started.desc() if newest_first else started)
    if statuses is not None:
        query = query.where(col(Cycle.status).in_(statuses))
    if decisions:
        query = query.options(selectinload(Cycle.decisions))  # type: ignore[arg-type]
    if orders:
        query = query.options(
            selectinload(Cycle.orders).selectinload(TradeOrder.fills)  # type: ignore[arg-type]
        )
    with Session(engine) as session:
        return list(session.exec(query.limit(limit)).all())


def recent_cycles(engine: Engine, count: int) -> list[Cycle]:
    """The last `count` cycles whose decisions acted (done, or failed after orders went
    out), newest first, with their decisions."""
    return find_cycles(
        engine, statuses=TRADED, newest_first=True, limit=count, decisions=True
    )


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


def latest_cycle_id(engine: Engine) -> int:
    """The id of the last cycle started, whatever its status."""
    with Session(engine) as session:
        cycle_id = session.exec(select(Cycle.id).order_by(col(Cycle.id).desc())).first()
    if cycle_id is None:
        raise LookupError("the journal has no cycle yet")
    return cycle_id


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
