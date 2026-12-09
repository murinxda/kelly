"""The read-only API behind the dashboard (D-044): Kelly's book and the reasons for it, not
a copy of Alpaca's own dashboard."""

from functools import cache
from typing import Annotated

from alpaca.trading.client import TradingClient
from fastapi import Depends, FastAPI, HTTPException, Query
from sqlalchemy import Engine

from kelly.broker import make_client
from kelly.journal import make_engine
from kelly.portfolio import Portfolio, read_portfolio
from kelly.settings import Settings
from kelly.timeline import CycleDetail, CycleSummary, list_cycles, read_cycle

app = FastAPI(title="Kelly")


@cache
def trading_client() -> TradingClient:
    """One Alpaca client for the API's life; tests replace it."""
    return make_client(Settings())


@cache
def journal() -> Engine:
    """One connection pool to the journal for the API's life; tests replace it."""
    return make_engine(Settings().database_url)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/portfolio")
def portfolio(
    client: Annotated[TradingClient, Depends(trading_client)],
    engine: Annotated[Engine, Depends(journal)],
) -> Portfolio:
    return read_portfolio(client, engine)


@app.get("/cycles")
def cycles(
    engine: Annotated[Engine, Depends(journal)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[CycleSummary]:
    """The last cycles, newest first: three a day, so 100 cover about a month."""
    return list_cycles(engine, limit)


@app.get("/cycles/{cycle_id}")
def cycle(engine: Annotated[Engine, Depends(journal)], cycle_id: int) -> CycleDetail:
    try:
        return read_cycle(engine, cycle_id)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
