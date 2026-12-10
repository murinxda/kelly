"""Kelly's orders for the dashboard's Positions page: its trades and the stops that filled,
newest first, with their fills. One page is read from the journal at a time."""

from datetime import datetime
from math import ceil

from pydantic import BaseModel
from sqlalchemy import Engine, func
from sqlalchemy.orm import selectinload
from sqlmodel import Session, col, select

from kelly.journal.models import Cycle, Fill, TradeOrder, is_stop

PAGE_SIZE = 50


class OrderRow(BaseModel):
    id: int
    cycle_id: int
    cycle_started_at: datetime
    symbol: str
    side: str  # buy or sell
    qty: int  # asked
    status: str  # Alpaca's
    stop: bool  # a trailing stop that filled at Alpaca between cycles (D-055)
    fills: list[Fill]
    filled_qty: int
    avg_price: float | None  # of the fills; none if nothing filled
    filled_at: datetime | None  # the last fill


class OrderPage(BaseModel):
    orders: list[OrderRow]
    page: int  # from 1
    pages: int  # at least 1, even with no order
    total: int


def list_orders(engine: Engine, page: int) -> OrderPage:
    """One page of the journal's orders, newest first: by their last fill, or their
    cycle's start if nothing filled. A stop is journaled by the cycle after it filled, so
    the cycle alone would date it too late. A page past the last one comes back empty."""
    last_fill = (
        select(Fill.trade_order_id, func.max(Fill.filled_at).label("at"))
        .group_by(col(Fill.trade_order_id))
        .subquery()
    )
    when = func.coalesce(last_fill.c.at, Cycle.started_at)
    with Session(engine) as session:
        total = session.exec(select(func.count()).select_from(TradeOrder)).one()
        rows = session.exec(
            select(TradeOrder, Cycle.started_at)
            .join(Cycle, col(TradeOrder.cycle_id) == Cycle.id)
            .outerjoin(last_fill, last_fill.c.trade_order_id == TradeOrder.id)
            .options(selectinload(TradeOrder.fills))  # type: ignore[arg-type]
            .order_by(when.desc(), col(TradeOrder.id).desc())
            .offset((page - 1) * PAGE_SIZE)
            .limit(PAGE_SIZE)
        ).all()
    return OrderPage(
        orders=[row(order, started_at) for order, started_at in rows],
        page=page,
        pages=max(1, ceil(total / PAGE_SIZE)),
        total=total,
    )


def row(order: TradeOrder, cycle_started_at: datetime) -> OrderRow:
    assert order.id is not None and order.cycle_id is not None
    filled = sum(f.qty for f in order.fills)
    return OrderRow(
        id=order.id,
        cycle_id=order.cycle_id,
        cycle_started_at=cycle_started_at,
        symbol=order.symbol,
        side=order.side,
        qty=order.qty,
        status=order.status,
        stop=is_stop(order),
        fills=order.fills,
        filled_qty=filled,
        avg_price=(
            sum(f.qty * float(f.price) for f in order.fills) / filled
            if filled
            else None
        ),
        filled_at=max((f.filled_at for f in order.fills), default=None),
    )
