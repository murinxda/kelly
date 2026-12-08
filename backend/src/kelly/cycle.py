"""One cycle of Kelly, from the data to the orders (step 8).

For now the execution of the last verdict: the orders it needs, checked against the live
price, sent symbol by symbol with each position's stop around its trades.
"""

import time
from collections.abc import Callable

import pandas as pd
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.trading.client import TradingClient

from kelly.broker import Position, get_borrowable
from kelly.execution import check_prices, plan_orders
from kelly.journal import TradeOrder
from kelly.market_data import get_latest_quotes
from kelly.orders import get_resting_stops, trade_symbol
from kelly.risk import Verdict


def execute(
    trading: TradingClient,
    data: StockHistoricalDataClient,
    cycle_id: int,
    verdicts: list[Verdict],
    signals: pd.DataFrame,
    positions: list[Position],
    equity: float,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[list[TradeOrder], list[str]]:
    """Send the orders the verdicts ask for; return the trades and a note for every
    target not followed.

    The shares are sized on the price the decision read (`signals["price"]`, D-033), and
    an opening is skipped if the live quote has moved too far from it since (D-032). The
    symbols with a reduction go first: what they free (buying power, borrowed shares) is
    there for the openings.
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
    if not orders:
        return [], notes
    # Fresh quotes: the decision took a minute or two since the pipeline read them.
    quotes = get_latest_quotes(data, tuple(dict.fromkeys(o.symbol for o in orders)))
    orders, skipped = check_prices(
        orders,
        decided=prices,
        quotes=quotes,
        range_width={str(s): float(w) for s, w in signals["range_width"].items()},
    )
    stops = get_resting_stops(trading)
    trail = {v.symbol: v.trail_percent for v in verdicts}
    trades: list[TradeOrder] = []
    # plan_orders puts reductions first, so symbols in their first order's place do too.
    for symbol in dict.fromkeys(o.symbol for o in orders):
        trades += trade_symbol(
            trading,
            cycle_id,
            symbol,
            [o for o in orders if o.symbol == symbol],
            current=current.get(symbol, 0),
            stop=stops.get(symbol),
            quote=quotes.get(symbol),
            trail_percent=trail[symbol],
            sleep=sleep,
        )
    return trades, notes + skipped
