"""The read-only API behind the dashboard (D-044): Kelly's book and the reasons for it, not
a copy of Alpaca's own dashboard."""

import logging
import secrets
from collections.abc import Callable
from functools import cache
from typing import Annotated

import pandas as pd
from alpaca.data.enums import DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.models import Trade
from alpaca.data.requests import StockLatestTradeRequest
from alpaca.trading.client import TradingClient
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from sqlalchemy import Engine

from kelly.api.history import OrderPage, list_orders
from kelly.api.portfolio import Portfolio, read_portfolio
from kelly.api.timeline import CycleDetail, CycleSummary, list_cycles, read_cycle
from kelly.data.market_data import get_hourly_bars, make_data_client
from kelly.evaluation.report import Closes, Evaluation, read_evaluation, remembered
from kelly.execution.broker import make_client
from kelly.journal.queries import make_engine
from kelly.settings import get_settings

log = logging.getLogger(__name__)

app = FastAPI(title="Kelly")


@cache
def trading_client() -> TradingClient:
    """One Alpaca client for the API's life; tests replace it."""
    return make_client(get_settings())


@cache
def journal() -> Engine:
    """One connection pool to the journal for the API's life; tests replace it."""
    return make_engine(get_settings().database_url)


@cache
def bar_closes() -> Closes:
    """Alpaca's closes of the forecast bars, for the live calibration and the fans, each
    fetched once (remembered); tests replace it."""
    data = make_data_client(get_settings())

    def closes(symbols: tuple[str, ...], bar_starts: pd.DatetimeIndex) -> pd.Series:
        # Bars not closed yet are not asked for: Alpaca would answer with no column.
        closed = bar_starts[
            bar_starts + pd.Timedelta(hours=1) <= pd.Timestamp.now("UTC")
        ]
        if closed.empty:
            return pd.Series(dtype=float)
        return get_hourly_bars(data, symbols, closed)["close"]

    return remembered(closes)


def last_spy_trade(data: StockHistoricalDataClient) -> float | None:
    """SPY's last trade, from the IEX feed (real time on the free plan). None if Alpaca's
    market data fails: the book still shows, without it."""
    request = StockLatestTradeRequest(symbol_or_symbols="SPY", feed=DataFeed.IEX)
    try:
        trade = data.get_stock_latest_trade(request)["SPY"]
    except Exception:
        log.warning("SPY's last trade not read", exc_info=True)
        return None
    assert isinstance(trade, Trade)
    return trade.price


@cache
def spy_price() -> Callable[[], float | None]:
    """SPY's last trade, asked each time; tests replace it."""
    data = make_data_client(get_settings())
    return lambda: last_spy_trade(data)


@cache
def api_token() -> str | None:
    """The token every call but /health must carry, if one is set (D-049); tests replace
    it."""
    token = get_settings().kelly_api_token
    return token.get_secret_value() if token else None


def require_token(
    request: Request, token: Annotated[str | None, Depends(api_token)]
) -> None:
    """Refuses a call without `Authorization: Bearer <token>`. The header is read from the
    request, not declared, so the OpenAPI schema and the generated types do not change."""
    if token is None:
        return
    sent = request.headers.get("authorization", "")
    if not secrets.compare_digest(sent.encode(), f"Bearer {token}".encode()):
        raise HTTPException(status_code=401, detail="missing or wrong token")


# Every route but /health, which the deploy script and a monitor call without a token.
PROTECTED = [Depends(require_token)]


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/portfolio", dependencies=PROTECTED)
def portfolio(
    client: Annotated[TradingClient, Depends(trading_client)],
    engine: Annotated[Engine, Depends(journal)],
    spy: Annotated[Callable[[], float | None], Depends(spy_price)],
) -> Portfolio:
    return read_portfolio(client, engine, spy())


@app.get("/cycles", dependencies=PROTECTED)
def cycles(
    engine: Annotated[Engine, Depends(journal)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[CycleSummary]:
    """The last cycles, newest first: three a day, so 100 cover about a month."""
    return list_cycles(engine, limit)


@app.get("/cycles/{cycle_id}", dependencies=PROTECTED)
def cycle(
    engine: Annotated[Engine, Depends(journal)],
    closes: Annotated[Closes, Depends(bar_closes)],
    cycle_id: int,
) -> CycleDetail:
    try:
        return read_cycle(engine, cycle_id, closes)
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@app.get("/orders", dependencies=PROTECTED)
def orders(
    engine: Annotated[Engine, Depends(journal)],
    page: Annotated[int, Query(ge=1)] = 1,
) -> OrderPage:
    """Every order Kelly sent and every stop that filled, newest first, 50 a page, with
    their fills."""
    return list_orders(engine, page)


@app.get("/evaluation", dependencies=PROTECTED)
def evaluation(
    engine: Annotated[Engine, Depends(journal)],
    closes: Annotated[Closes, Depends(bar_closes)],
) -> Evaluation:
    """Are the decisions sound? Computed from the journal on each call (D-051 to D-053);
    the dashboard caches it."""
    return read_evaluation(engine, closes)
