"""Reading and writing the journal: the database connection, a cycle saved and loaded
whole, and the questions the cycle, the API and the evaluation ask of it."""

from collections.abc import Collection
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, event
from sqlalchemy.orm import selectinload
from sqlmodel import Session, SQLModel, col, create_engine, select

from kelly.journal.models import (
    STOP_PREFIX,
    TRADED,
    Cycle,
    Decision,
    NewsScore,
    TradeOrder,
)


def make_engine(database_url: str) -> Engine:
    """Connect and create any missing table. SQLite locally, Postgres in production
    (D-041). Neon suspends idle databases, so each connection is checked before use."""
    engine = create_engine(database_url, pool_pre_ping=True)
    if engine.dialect.name == "sqlite":
        event.listen(engine, "connect", enable_foreign_keys)
    SQLModel.metadata.create_all(engine)
    return engine


def enable_foreign_keys(dbapi_connection: Any, _: Any) -> None:
    """SQLite ignores foreign keys unless asked: check them, like Postgres does."""
    dbapi_connection.execute("PRAGMA foreign_keys=ON")


def save_cycle(engine: Engine, cycle: Cycle) -> int:
    """Save a cycle with its children in one transaction; return its id. Not expired at
    commit, so the cycle stays readable once the session is closed."""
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
    """Cycles by start time, optionally filtered and limited. Decisions and orders load
    now if asked: they cannot once the session is closed."""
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
    """Per symbol, the long or short of the last traded cycle. One cycle is enough: each
    has a decision for every symbol, so keeping a position means restating it."""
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


def scored_articles(engine: Engine, prompt_version: str) -> set[tuple[int, str]]:
    """The (article, symbol) pairs already scored with this prompt version: not paid
    for twice."""
    with Session(engine) as session:
        pairs = session.exec(
            select(NewsScore.article_id, NewsScore.symbol).where(
                NewsScore.prompt_version == prompt_version
            )
        ).all()
    return set(pairs)


def save_scores(engine: Engine, scores: list[NewsScore]) -> None:
    """Not expired at commit, like a cycle: the scores stay readable afterwards."""
    with Session(engine, expire_on_commit=False) as session:
        session.add_all(scores)
        session.commit()


def news_scores(
    engine: Engine, prompt_version: str, start: datetime, end: datetime
) -> list[NewsScore]:
    """The scores of the articles published in [start, end), oldest first."""
    with Session(engine) as session:
        scores = session.exec(
            select(NewsScore)
            .where(
                NewsScore.prompt_version == prompt_version,
                col(NewsScore.published) >= start,
                col(NewsScore.published) < end,
            )
            .order_by(col(NewsScore.published), col(NewsScore.symbol))
        ).all()
    return list(scores)
