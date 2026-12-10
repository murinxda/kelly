from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from kelly.api import history
from kelly.api.app import api_token, app, journal
from kelly.api.history import list_orders
from kelly.journal.models import Cycle, Fill, TradeOrder
from kelly.journal.queries import make_engine, save_cycle


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 9, hour, minute, tzinfo=UTC)


def order(
    client_order_id: str, side: str, qty: int, *fills: tuple[int, str, datetime]
) -> TradeOrder:
    return TradeOrder(
        client_order_id=client_order_id,
        symbol="XLE",
        side=side,
        qty=qty,
        status="filled" if fills else "canceled",
        fills=[Fill(qty=q, price=Decimal(p), filled_at=t) for q, p, t in fills],
    )


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    """Two cycles on XLE: the first opens a short of 50 in two fills; its stop fills for
    20 shares before the second cycle, which journals it, buys back the other 30 and
    sends a sale that fills nothing."""
    engine = make_engine(f"sqlite:///{tmp_path / 'journal.db'}")
    save_cycle(
        engine,
        Cycle(
            started_at=at(15, 20),
            status="done",
            decisions=[],
            orders=[
                order(
                    "kelly-1-XLE",
                    "sell",
                    50,
                    (30, "62.00", at(15, 30)),
                    (20, "61.00", at(15, 31)),
                )
            ],
        ),
    )
    save_cycle(
        engine,
        Cycle(
            started_at=at(17, 20),
            status="done",
            decisions=[],
            orders=[
                order("stop-abc", "buy", 20, (20, "62.60", at(16))),
                order("kelly-2-XLE", "buy", 30, (30, "60.60", at(17, 30))),
                order("kelly-2-XLE-sell", "sell", 10),
            ],
        ),
    )
    return engine


def test_orders_newest_first_with_their_fills(engine: Engine) -> None:
    page = list_orders(engine, 1)

    assert (page.page, page.pages, page.total) == (1, 1, 4)
    rows = [
        (o.cycle_id, o.side, o.filled_qty, o.avg_price, o.stop) for o in page.orders
    ]
    assert rows == [
        (2, "buy", 30, 60.6, False),
        # Nothing filled: no price, dated by its cycle's start (17:20).
        (2, "sell", 0, None, False),
        # Journaled by cycle 2 but filled at 16:00: before cycle 2's orders.
        (2, "buy", 20, 62.6, True),
        # 30 at 62 and 20 at 61.
        (1, "sell", 50, pytest.approx(61.6), False),
    ]
    assert page.orders[1].filled_at is None
    assert page.orders[1].cycle_started_at == at(17, 20)
    assert page.orders[2].filled_at == at(16)
    assert [f.qty for f in page.orders[3].fills] == [30, 20]


def test_orders_by_pages(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(history, "PAGE_SIZE", 3)

    first, second, past = (list_orders(engine, n) for n in (1, 2, 3))

    assert [len(p.orders) for p in (first, second, past)] == [3, 1, 0]
    assert (first.pages, past.pages) == (2, 2)
    assert second.orders[0].cycle_id == 1  # the oldest last


def test_empty_journal_has_one_empty_page(tmp_path: Path) -> None:
    page = list_orders(make_engine(f"sqlite:///{tmp_path / 'empty.db'}"), 1)

    assert (page.orders, page.pages, page.total) == ([], 1, 0)


@pytest.fixture
def api(engine: Engine) -> Iterator[TestClient]:
    app.dependency_overrides[journal] = lambda: engine
    app.dependency_overrides[api_token] = lambda: None
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_orders_route(api: TestClient) -> None:
    body = api.get("/orders?page=1").json()

    assert body["total"] == 4
    assert body["orders"][0]["avg_price"] == pytest.approx(60.6)
    assert api.get("/orders?page=0").status_code == 422
