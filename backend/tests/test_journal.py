from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError, StatementError
from sqlmodel import Session

from kelly.journal import (
    Cycle,
    Decision,
    Fill,
    TradeOrder,
    UTCDateTime,
    load_cycle,
    make_engine,
    save_cycle,
)


def test_creates_tables() -> None:
    engine = make_engine("sqlite://")

    assert set(inspect(engine).get_table_names()) == {
        "cycle",
        "decision",
        "trade_order",
        "fill",
    }


def spy_order() -> TradeOrder:
    return TradeOrder(
        client_order_id="kelly-1-SPY",
        symbol="SPY",
        side="buy",
        qty=3,
        limit_price=Decimal("680.5"),
        status="new",
    )


def test_client_order_id_is_unique() -> None:
    engine = make_engine("sqlite://")

    cycle = Cycle(
        started_at=datetime(2026, 12, 7, 15, 20, tzinfo=UTC),
        status="running",
        orders=[spy_order(), spy_order()],
    )

    with Session(engine) as session:
        session.add(cycle)
        with pytest.raises(IntegrityError):
            session.commit()


def test_foreign_keys_are_checked() -> None:
    # SQLite ignores them by default; Postgres would refuse an order of a missing cycle.
    engine = make_engine("sqlite://")
    order = spy_order()
    order.cycle_id = 42

    with Session(engine) as session:
        session.add(order)
        with pytest.raises(IntegrityError):
            session.commit()


def full_cycle() -> Cycle:
    paris = timezone(timedelta(hours=1))
    order = spy_order()
    order.fills = [
        Fill(
            filled_at=datetime(2026, 12, 7, 15, 30, 1, tzinfo=UTC),
            qty=2,
            price=Decimal("680.4033"),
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
                thesis="Uptrend into CPI.",
                invalidation=Decimal("672.5"),
                target=Decimal("688.0"),
                horizon_hours=7,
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
    [decision] = cycle.decisions
    assert decision.rationale == "P(up) 0.58, range 1.2%"
    assert decision.invalidation == Decimal("672.5")
    assert decision.horizon_hours == 7
    [order] = cycle.orders
    assert order.client_order_id == "kelly-1-SPY"
    assert order.qty - sum(f.qty for f in order.fills) == 1  # unfilled quantity
    # Prices come back exact, sub-penny included.
    assert order.limit_price == Decimal("680.5")
    assert order.fills[0].price == Decimal("680.4033")
    assert order.fills[0].filled_at.tzinfo == UTC


def test_saved_cycle_stays_usable() -> None:
    engine = make_engine("sqlite://")
    cycle = full_cycle()

    save_cycle(engine, cycle)

    assert cycle.decisions[0].symbol == "SPY"
    assert cycle.orders[0].fills[0].qty == 2


def test_dates_read_back_in_utc_from_postgres() -> None:
    # Postgres returns a date in the connection's time zone, e.g. Paris.
    paris = timezone(timedelta(hours=1))
    stored = datetime(2026, 12, 7, 16, 20, tzinfo=paris)

    value = UTCDateTime().process_result_value(stored, make_engine("sqlite://").dialect)

    assert value == stored
    assert value is not None and value.tzinfo == UTC


def test_unknown_cycle_fails() -> None:
    engine = make_engine("sqlite://")

    with pytest.raises(LookupError):
        load_cycle(engine, 42)


def test_naive_datetime_is_refused() -> None:
    engine = make_engine("sqlite://")
    cycle = Cycle(started_at=datetime(2026, 12, 7, 15, 20), status="running")

    with pytest.raises(StatementError):
        save_cycle(engine, cycle)
