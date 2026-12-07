import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from kelly.journal import Order, make_engine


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
