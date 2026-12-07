from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError, StatementError
from sqlmodel import Session

from kelly.journal import (
    Cycle,
    Decision,
    Fill,
    Order,
    load_cycle,
    make_engine,
    save_cycle,
)


def test_creates_tables() -> None:
    engine = make_engine("sqlite://")

    assert set(inspect(engine).get_table_names()) == {
        "cycle",
        "decision",
        "order",
        "fill",
    }


def spy_order() -> Order:
    return Order(
        cycle_id=1,
        client_order_id="kelly-1-SPY",
        symbol="SPY",
        side="buy",
        qty=3.0,
        limit_price=680.5,
        status="new",
    )


def test_client_order_id_is_unique() -> None:
    engine = make_engine("sqlite://")

    with Session(engine) as session:
        session.add(spy_order())
        session.add(spy_order())
        with pytest.raises(IntegrityError):
            session.commit()


def full_cycle() -> Cycle:
    paris = timezone(timedelta(hours=1))
    order = spy_order()
    order.fills = [
        Fill(
            filled_at=datetime(2026, 12, 7, 15, 30, 1, tzinfo=UTC), qty=2.0, price=680.4
        )
    ]
    return Cycle(
        started_at=datetime(2026, 12, 7, 16, 20, tzinfo=paris),
        finished_at=datetime(2026, 12, 7, 15, 21, tzinfo=UTC),
        status="done",
        inputs={"SPY": {"last_close": 680.1, "p_up": 0.58}},
        prompt="Decide the book.",
        llm_output={"SPY": {"direction": "long", "size": 0.08}},
        decisions=[
            Decision(
                symbol="SPY",
                direction="long",
                size=0.08,
                confidence=0.6,
                rationale="P(up) 0.58, range 1.2%",
                approved_size=0.08,
            )
        ],
        orders=[order],
    )


def test_saves_and_loads_a_full_cycle() -> None:
    engine = make_engine("sqlite://")

    cycle_id = save_cycle(engine, full_cycle())
    cycle = load_cycle(engine, cycle_id)

    # Dates come back in UTC, with their time zone, whatever zone they were written in.
    assert cycle.started_at == datetime(2026, 12, 7, 15, 20, tzinfo=UTC)
    assert cycle.started_at.tzinfo == UTC
    assert cycle.inputs == {"SPY": {"last_close": 680.1, "p_up": 0.58}}
    assert cycle.llm_output == {"SPY": {"direction": "long", "size": 0.08}}
    assert [d.rationale for d in cycle.decisions] == ["P(up) 0.58, range 1.2%"]
    [order] = cycle.orders
    assert order.client_order_id == "kelly-1-SPY"
    assert order.qty - sum(f.qty for f in order.fills) == 1.0  # unfilled quantity
    assert order.fills[0].filled_at.tzinfo == UTC


def test_unknown_cycle_fails() -> None:
    engine = make_engine("sqlite://")

    with pytest.raises(LookupError):
        load_cycle(engine, 42)


def test_naive_datetime_is_refused() -> None:
    engine = make_engine("sqlite://")
    cycle = Cycle(started_at=datetime(2026, 12, 7, 15, 20), status="running")

    with pytest.raises(StatementError):
        save_cycle(engine, cycle)
