"""Execution of a cycle's verdict: from the risk engine's approved sizes to the orders
at Alpaca, symbol by symbol, each with its stop around its trades (D-016, D-021, D-032).

`planning.py` says which orders (pure), `orders.py` sends them; this reads what both
need from Alpaca (easy-to-borrow list, fresh quotes, resting stops) and runs them in turn.
"""

import time
from collections.abc import Callable

import pandas as pd
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.trading.client import TradingClient

from kelly.data.market_data import get_latest_quotes
from kelly.execution.broker import Position, get_borrowable
from kelly.execution.orders import get_resting_stops, trade_symbol
from kelly.execution.planning import check_prices, plan_orders
from kelly.journal.models import TradeOrder
from kelly.risk.engine import Verdict


def execute(
    trading: TradingClient,
    data: StockHistoricalDataClient,
    cycle_id: int,
    verdicts: list[Verdict],
    signals: pd.DataFrame,
    positions: list[Position],
    equity: float,
    sleep: Callable[[float], None] = time.sleep,
    *,
    dry_run: bool = False,
    trades: list[TradeOrder] | None = None,
) -> tuple[list[TradeOrder], list[str]]:
    """Send the orders the verdicts ask for; return the trades and a note for every
    target not followed. Each symbol's trades are added to `trades` as soon as they are
    done, so a caller passing its list keeps them if a later symbol fails.

    The shares are sized on the price the decision read (`signals["price"]`, D-033), and
    an opening is skipped if the live quote has moved too far from it since (D-032). The
    symbols with a reduction go first: what they free (buying power, borrowed shares) is
    there for the openings. A dry run stops before sending: every order that passed the
    checks gets a note instead.
    """
    prices = {str(s): float(p) for s, p in signals["price"].items()}
    current = {p.symbol: int(p.qty) for p in positions}
    symbols = tuple(v.symbol for v in verdicts)
    orders, notes = plan_orders(
        verdicts,
        equity=equity,
        prices=prices,
        current=current,
        borrowable=get_borrowable(trading, symbols),
    )
    trades = [] if trades is None else trades
    if not orders:
        return trades, notes
    # Fresh quotes: the decision took a minute or two since the pipeline read them.
    quotes = get_latest_quotes(data, tuple(dict.fromkeys(o.symbol for o in orders)))
    orders, skipped = check_prices(
        orders,
        decided=prices,
        quotes=quotes,
        range_width={str(s): float(w) for s, w in signals["range_width"].items()},
    )
    if dry_run:
        unsent = [f"{o.symbol}: dry run, {o.side} {o.qty} not sent" for o in orders]
        return trades, notes + skipped + unsent
    stops = get_resting_stops(trading)
    trail = {v.symbol: v.trail_percent for v in verdicts}
    # plan_orders puts reductions first, so symbols in their first order's place do too.
    for symbol in dict.fromkeys(o.symbol for o in orders):
        trade_symbol(  # in place: the caller's list grows trade by trade
            trading,
            cycle_id,
            symbol,
            [o for o in orders if o.symbol == symbol],
            current=current.get(symbol, 0),
            stop=stops.get(symbol),
            quote=quotes.get(symbol),
            trail_percent=trail[symbol],
            trades=trades,
            sleep=sleep,
        )
    return trades, notes + skipped
