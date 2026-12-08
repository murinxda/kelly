"""One cycle of Kelly, from the data to the orders, saved in the journal (step 8).

`run_cycle` reads the market and the account, asks for a decision, records it, and sends
the orders of the last verdict (`execute`): checked against the live price, symbol by
symbol, with each position's stop around its trades.
"""

import json
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.trading.client import TradingClient
from mistralai.client import Mistral
from sqlalchemy import Engine
from timestral import TimestralForecaster

from kelly.broker import (
    Position,
    get_account,
    get_borrowable,
    get_positions,
    market_is_open,
)
from kelly.execution import check_prices, plan_orders
from kelly.journal import (
    Cycle,
    Decision,
    TradeOrder,
    expired_symbols,
    latest_theses,
    save_cycle,
    set_deadline,
)
from kelly.known_future import session_bar_starts
from kelly.llm import ToolContext, decide_book
from kelly.market_data import get_latest_quotes
from kelly.orders import get_resting_stops, trade_symbol
from kelly.pipeline import forecast_universe
from kelly.risk import Verdict

NEW_YORK = ZoneInfo("America/New_York")


def run_cycle(
    trading: TradingClient,
    data: StockHistoricalDataClient,
    forecaster: TimestralForecaster,
    mistral: Mistral,
    engine: Engine,
    now: datetime,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Run one cycle and return its id in the journal (D-037).

    The cycle is saved as running first: its id goes in the order ids, and a cycle that
    crashes stays visible. Its decisions are saved before any order is sent, so an order
    always has the decision behind it in the journal. Orders go only while the market is
    open and the LLM submitted a book.
    """
    # Empty lists, not left unset: once saved, the cycle is out of its session, where an
    # unset list could not be loaded to append to.
    cycle = Cycle(started_at=now, status="running", decisions=[], orders=[])
    cycle_id = save_cycle(engine, cycle)
    # The market's date, not the machine's: from Paris after 18:00 it is already tomorrow.
    today = now.astimezone(NEW_YORK).date()
    signals, forecasts = forecast_universe(trading, data, forecaster, today)
    equity = get_account(trading).equity
    positions = get_positions(trading)
    market_open = market_is_open(trading)
    theses = latest_theses(engine)  # this cycle is still running: it does not count
    expired = expired_symbols(theses, now, [p.symbol for p in positions])
    prompt, targets, submissions = decide_book(
        mistral,
        signals,
        positions,
        equity,
        now,
        ToolContext(forecasts, engine, market_open, expired),
    )
    cycle.inputs = {
        "signals": json.loads(signals.to_json(orient="index", date_format="iso")),
        "positions": [p.model_dump() for p in positions],
        "equity": equity,
        "market_open": market_open,
        "expired": sorted(expired),
    }
    cycle.prompt = prompt
    cycle.llm_output = {"submissions": [s.model_dump(mode="json") for s in submissions]}

    # One decision per symbol: what the LLM (or the code, for a flat) proposed, what the
    # risk engine kept of it, and its deadline.
    verdicts = submissions[-1].verdicts if submissions else []
    by_symbol = {v.symbol: v for v in verdicts}
    weights = {p.symbol: p.market_value / equity for p in positions}
    session_starts = session_bar_starts(trading, today, today + timedelta(days=10))
    for target in targets.targets:
        decision = Decision(**target.model_dump())
        verdict = by_symbol.get(target.symbol)
        decision.approved_size = verdict.approved_size if verdict else target.size
        decision.risk_note = "; ".join(verdict.notes if verdict else []) or None
        set_deadline(
            decision,
            theses.get(target.symbol),
            weights.get(target.symbol, 0.0),
            target.symbol in expired,
            now,
            session_starts,
        )
        cycle.decisions.append(decision)
    save_cycle(engine, cycle)

    if market_open and verdicts:
        trades, notes = execute(
            trading, data, cycle_id, verdicts, signals, positions, equity, sleep
        )
        cycle.orders = trades
        # Each note starts with its symbol ("XLE: not easy to borrow, ...").
        for decision in cycle.decisions:
            mine = [n for n in notes if n.startswith(f"{decision.symbol}: ")]
            decision.risk_note = (
                "; ".join(filter(None, [decision.risk_note, *mine])) or None
            )
    cycle.status = "done"
    cycle.finished_at = datetime.now(UTC)
    save_cycle(engine, cycle)
    return cycle_id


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
