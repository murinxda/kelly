"""Journal: every cycle saved in full, so any decision can be audited and replayed.

One cycle has many decisions (one per symbol) and many orders; one order has fills.
Snapshots that change shape as Kelly grows (inputs, LLM output) are stored as JSON.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Column, Engine
from sqlmodel import Field, SQLModel, create_engine


class Cycle(SQLModel, table=True):
    """One run of the pipeline: what Kelly saw, what it asked the LLM, what came back."""

    id: int | None = Field(default=None, primary_key=True)
    started_at: datetime
    finished_at: datetime | None = None
    status: str  # running, done or failed
    error: str | None = None
    # Forecasts, signals and portfolio as Kelly saw them.
    inputs: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    prompt: str | None = None
    llm_output: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))


class Decision(SQLModel, table=True):
    """The LLM's proposal for one symbol, and what the risk engine kept of it."""

    id: int | None = Field(default=None, primary_key=True)
    cycle_id: int = Field(foreign_key="cycle.id", index=True)
    symbol: str
    direction: str  # long, short or flat
    size: float  # proposed, fraction of equity
    confidence: float
    rationale: str
    approved_size: float | None = None  # after the risk engine
    risk_note: str | None = None  # why the risk engine changed it, if it did


class Order(SQLModel, table=True):
    """One order sent to Alpaca. `client_order_id` is unique: a retried cycle cannot send
    the same order twice."""

    id: int | None = Field(default=None, primary_key=True)
    cycle_id: int = Field(foreign_key="cycle.id", index=True)
    client_order_id: str = Field(unique=True)
    symbol: str
    side: str  # buy or sell
    qty: float
    limit_price: float
    alpaca_id: str | None = None
    status: str  # Alpaca's order status


class Fill(SQLModel, table=True):
    """One execution of an order. An IOC order can fill partly, so the unfilled quantity
    is the order's qty minus its fills."""

    id: int | None = Field(default=None, primary_key=True)
    order_id: int = Field(foreign_key="order.id", index=True)
    filled_at: datetime
    qty: float
    price: float


def make_engine(database_url: str) -> Engine:
    """Connect to the database and create any missing table."""
    engine = create_engine(database_url)
    SQLModel.metadata.create_all(engine)
    return engine
