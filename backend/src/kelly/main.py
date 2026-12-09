"""The read-only API behind the dashboard (D-044): Kelly's book and the reasons for it, not
a copy of Alpaca's own dashboard."""

from functools import cache
from typing import Annotated

from alpaca.trading.client import TradingClient
from fastapi import Depends, FastAPI
from sqlalchemy import Engine

from kelly.broker import make_client
from kelly.journal import make_engine
from kelly.portfolio import Portfolio, read_portfolio
from kelly.settings import Settings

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
