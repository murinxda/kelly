"""Kelly's book now, for the dashboard (D-044): each position from Alpaca with its resting
stop and the thesis Kelly holds it for, from the journal."""

from alpaca.trading.client import TradingClient
from pydantic import BaseModel
from sqlalchemy import Engine

from kelly.execution.broker import (
    Position,
    exposure,
    get_account,
    get_positions,
    weights,
)
from kelly.execution.orders import get_resting_stops
from kelly.journal.models import Decision
from kelly.journal.queries import latest_theses, recent_cycles
from kelly.risk.engine import MAX_GROSS, MAX_NET
from kelly.risk.stops import RestingStop


class HeldPosition(BaseModel):
    position: Position
    stop: RestingStop | None  # the trailing stop resting at Alpaca, if any
    # None: a position no thesis explains (one Kelly does not manage, or a journal gap).
    thesis: Decision | None
    # The last cycle, when it decided flat and the position is still held: its close
    # filled partly, or was never sent (the cycle failed first, or a stop moved the
    # position). The next cycle closes the rest (D-057).
    closed_in: int | None = None


class Portfolio(BaseModel):
    equity: float
    gross: float  # sum of absolute weights, as the risk engine counts it
    net: float  # longs minus shorts
    max_gross: float  # the risk engine's limits (D-003), to show Kelly's room
    max_net: float
    # SPY's last trade now, to end the market's curve at the same time as Kelly's; none if
    # Alpaca's market data did not answer.
    spy: float | None
    positions: list[HeldPosition]


def read_portfolio(
    client: TradingClient, engine: Engine, spy: float | None
) -> Portfolio:
    """The book now, read live from Alpaca (it moves between cycles: prices, triggered
    stops), each position with the thesis of the last completed cycle (D-037)."""
    equity = get_account(client).equity
    positions = get_positions(client)
    stops = get_resting_stops(client)
    theses = latest_theses(engine)
    cycles = recent_cycles(engine, 1)
    # A thesis already explains a position: a long or short the risk engine cut to flat
    # shows its thesis, not "closing", as the dashboard did before (D-057).
    flats = {
        d.symbol: d.cycle_id
        for d in (cycles[0].decisions if cycles else [])
        if (d.approved_direction or d.direction) == "flat" and d.symbol not in theses
    }
    gross, net = exposure(weights(positions, equity).values())
    return Portfolio(
        equity=equity,
        gross=gross,
        net=net,
        max_gross=MAX_GROSS,
        max_net=MAX_NET,
        spy=spy,
        positions=[
            HeldPosition(
                position=p,
                stop=stops.get(p.symbol),
                thesis=theses.get(p.symbol),
                closed_in=flats.get(p.symbol),
            )
            for p in positions
        ],
    )
