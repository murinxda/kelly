"""The journal: every cycle in full, so any decision can be audited and replayed.

Snapshots whose shape grows (inputs, LLM output) are JSON. Prices are 4-decimal exact
decimals (fills can be sub-penny); quantities are whole shares (D-021).
"""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import JSON, Column, DateTime, Dialect, TypeDecorator
from sqlmodel import Field, Relationship, SQLModel

from kelly.agent.decision import TargetPosition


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
        # SQLite drops the time zone, Postgres uses the connection's: both end in UTC.
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class RecordedPosition(BaseModel):
    """A position as the cycle read it from Alpaca; the other fields are kept as read."""

    model_config = ConfigDict(extra="allow")
    symbol: str
    qty: float
    market_value: float  # signed: negative for a short


class RecordedSignal(BaseModel):
    """A symbol's signals as forecast_universe gave them; older cycles may lack some."""

    model_config = ConfigDict(extra="allow")
    last_bar: datetime | None = None
    last_close: float | None = None
    price: float | None = None  # the live price the signals are read from
    median_price: float | None = None
    median_return: float | None = None
    p_up: float | None = None
    range_width: float | None = None


class CycleInputs(BaseModel):
    """What a cycle saw before deciding. Stored as JSON, read back through this model: a
    field added later has a default, so older cycles still read."""

    signals: dict[str, RecordedSignal] = {}
    positions: list[RecordedPosition] | None = None  # None: the book was not recorded
    equity: float | None = None
    book_read_at: datetime | None = None  # since D-055
    market_open: bool = False
    expired: list[str] = []
    forecasts: dict[str, Any] = {}  # forecast_record's shape (D-046)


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

    def read_inputs(self) -> CycleInputs:
        return CycleInputs.model_validate(self.inputs)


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


# A stop that filled between cycles is journaled with the cycle that found it (D-055).
STOP_PREFIX = "stop-"


def is_stop(order: TradeOrder) -> bool:
    """Whether the order is a trailing stop that filled at Alpaca, not a trade Kelly sent."""
    return order.client_order_id.startswith(STOP_PREFIX)


# Cycles whose decisions reached the account, at least in part.
TRADED = ("done", "failed_after_orders")


class NewsScore(SQLModel, table=True):
    """An article's score for one symbol, by Mistral Small 4 (step 13). Kept apart from
    the cycles: scored once, read by every cycle and by the backtest. A new prompt
    version scores the articles again, next to the old scores."""

    __tablename__ = "news_score"

    article_id: int = Field(primary_key=True)  # Alpaca's article id
    symbol: str = Field(primary_key=True)
    prompt_version: str = Field(primary_key=True)
    published: datetime = Field(sa_type=UTCDateTime, index=True)
    headline: str
    sentiment: float  # from -1 (bad for the stock) to 1 (good)
    relevance: float  # from 0 (only mentions it) to 1 (about it)
    model: str
