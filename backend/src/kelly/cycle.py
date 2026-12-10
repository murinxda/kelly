"""One cycle of Kelly, from the data to the orders, saved in the journal (step 8).

`run_cycle` reads the market and the account, asks for a decision, records it, and sends
the orders of the last verdict (`execute`): checked against the live price, symbol by
symbol, with each position's stop around its trades.
"""

import json
import logging
import signal
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import FrameType
from typing import TYPE_CHECKING, Any

import pandas as pd
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.trading.client import TradingClient
from mistralai.client import Mistral
from sqlalchemy import Engine

from kelly.agent.llm import ToolContext, decide_book, transcript
from kelly.data.calendar import session_bar_starts
from kelly.data.market_data import get_latest_quotes
from kelly.execution.broker import (
    Position,
    get_account,
    get_borrowable,
    get_positions,
    market_is_open,
)
from kelly.execution.orders import (
    filled_stops,
    get_resting_stops,
    missed_orders,
    trade_symbol,
)
from kelly.execution.planning import check_prices, plan_orders
from kelly.forecast.pipeline import forecast_record, forecast_universe
from kelly.journal.models import Cycle, Decision, TradeOrder, is_stop
from kelly.journal.queries import journaled, latest_theses, save_cycle
from kelly.journal.render import decision_change
from kelly.risk.deadlines import expired_symbols, set_deadline
from kelly.risk.engine import Verdict
from kelly.settings import NEW_YORK, UNIVERSE

if TYPE_CHECKING:  # loaded only when the model is (timestral.load_forecaster): the
    # API imports this module and must not load Timestral and torch
    from timestral import TimestralForecaster

# A normal cycle takes a few minutes; the next one starts an hour later (D-038).
TIME_LIMIT = 20 * 60

log = logging.getLogger(__name__)


def run_cycle(
    trading: TradingClient,
    data: StockHistoricalDataClient,
    forecaster: "TimestralForecaster",
    mistral: Mistral,
    engine: Engine,
    now: datetime,
    sleep: Callable[[float], None] = time.sleep,
    *,
    dry_run: bool = False,
) -> int:
    """Run one cycle and return its id in the journal (D-037).

    The cycle is saved as running first: its id goes in the order ids, and a cycle that
    crashes stays visible. Any error, or the cycle running past TIME_LIMIT, ends it as
    failed with the error in the journal (D-014, D-038): no order goes out if it happens
    before execution, and the next cycle starts afresh from the positions at Alpaca.

    A dry run does everything but send the orders: it records the orders it would send,
    and ends as `dry_run`, not `done`, so its decisions never count as theses (D-039).
    """
    # Empty lists, not left unset: once saved, the cycle is out of its session, where an
    # unset list could not be loaded to append to.
    cycle = Cycle(started_at=now, status="running", decisions=[], orders=[])
    cycle_id = save_cycle(engine, cycle)
    log.info("cycle %s started%s", cycle_id, " (dry run)" if dry_run else "")
    try:
        with time_limit(TIME_LIMIT):
            steps(
                cycle,
                cycle_id,
                trading,
                data,
                forecaster,
                mistral,
                engine,
                now,
                sleep,
                dry_run=dry_run,
            )
        cycle.status = "dry_run" if dry_run else "done"
    except (Exception, CycleTimeout) as error:
        log.exception("cycle %s failed", cycle_id)
        # Once orders went out, the positions follow this cycle's decisions, at least in
        # part: they stand as theses, like a done cycle's (D-038). A stop it journaled
        # filled at Alpaca on its own: it does not count. An order sent just before the
        # time limit fired is not in the journal yet: Alpaca is asked for it (D-056).
        if not dry_run:
            cycle.orders += missed_orders(
                trading, cycle_id, now, {o.client_order_id for o in cycle.orders}
            )
        sent = any(not is_stop(o) for o in cycle.orders)
        cycle.status = "failed_after_orders" if sent else "failed"
        cycle.error = f"{type(error).__name__}: {error}"
    cycle.finished_at = datetime.now(UTC)
    save_cycle(engine, cycle)
    log.info("%s", summary(cycle))
    return cycle_id


def summary(cycle: Cycle) -> str:
    """The cycle in a few lines for the log: each decision with the size the risk engine
    approved and its notes, then each order sent. The journal has the rest."""
    assert cycle.finished_at is not None
    seconds = (cycle.finished_at - cycle.started_at).total_seconds()
    error = f": {cycle.error}" if cycle.error else ""
    lines = [f"cycle {cycle.id} {cycle.status} in {seconds:.0f} s{error}"]
    quiet = []  # flat with nothing to say: one line for all of them
    for d in cycle.decisions:
        if d.direction == "flat" and not d.risk_note:
            quiet.append(d.symbol)
            continue
        lines.append(
            f"  {d.symbol:<5} {decision_change(d)}  {d.risk_note or ''}".rstrip()
        )
    if quiet:
        lines.append(f"  flat: {', '.join(quiet)}")
    for o in cycle.orders:
        filled = sum(f.qty for f in o.fills)
        kind = "stop" if is_stop(o) else "order"
        lines.append(
            f"  {kind} {o.symbol} {o.side} {o.qty}: {o.status}, {filled} filled"
        )
    return "\n".join(lines)


def steps(
    cycle: Cycle,
    cycle_id: int,
    trading: TradingClient,
    data: StockHistoricalDataClient,
    forecaster: "TimestralForecaster",
    mistral: Mistral,
    engine: Engine,
    now: datetime,
    sleep: Callable[[float], None],
    *,
    dry_run: bool,
) -> None:
    """The cycle's steps, recorded in `cycle` as they go. Its decisions are saved before
    any order is sent, so an order always has the decision behind it in the journal.
    Orders go only while the market is open and the LLM submitted a book."""
    # The market's date, not the machine's: from Paris after 18:00 it is already tomorrow.
    today = now.astimezone(NEW_YORK).date()
    signals, forecasts = forecast_universe(trading, data, forecaster, today)
    log.info("forecast: %d symbols", len(signals))
    equity = get_account(trading).equity
    book_read_at = datetime.now(UTC)
    positions = get_positions(trading)
    # The stops that filled since the last cycle: the journal sees them now, with their
    # time, for the benchmark (D-055). It splits Kelly's exposure at book_read_at: a stop
    # filled before it is out of these positions, one filled after (between the two
    # reads) counts from the next segment. One already journaled is not saved again.
    # Bookkeeping only: if Alpaca fails here, the cycle goes on, and the next one reads
    # them (50 closed orders back per symbol). A timeout is no Exception: it still stops.
    try:
        stops = filled_stops(trading, UNIVERSE)
    except Exception:
        log.warning("stop fills not read, the next cycle will", exc_info=True)
        stops = []
    known = journaled(engine, [s.client_order_id for s in stops])
    cycle.orders += [s for s in stops if s.client_order_id not in known]
    market_open = market_is_open(trading)
    log.info(
        "equity %.2f, %d positions, market %s",
        equity,
        len(positions),
        "open" if market_open else "closed",
    )
    theses = latest_theses(engine)  # this cycle is still running: it does not count
    expired = expired_symbols(theses, now, [p.symbol for p in positions])
    # What Kelly saw, kept before the decision: a cycle whose decision fails keeps it too.
    cycle.inputs = {
        "signals": json.loads(signals.to_json(orient="index", date_format="iso")),
        "positions": [p.model_dump() for p in positions],
        "equity": equity,
        "book_read_at": book_read_at.isoformat(),
        "market_open": market_open,
        "expired": sorted(expired),
        "forecasts": forecast_record(forecasts),
    }
    messages: list[Any] = []  # the LLM conversation, for the journal (D-047)
    try:
        prompt, targets, submissions = decide_book(
            mistral,
            signals,
            positions,
            equity,
            now,
            ToolContext(forecasts, engine, market_open, expired),
            messages,
        )
    except BaseException:
        # A failed decision is when the conversation helps most: the prompt and what the
        # agent did go into the journal with the error (D-047). The prompt is the second
        # message, after the system prompt.
        if messages:
            cycle.prompt = messages[1]["content"]
            cycle.llm_output = {"submissions": [], "transcript": transcript(messages)}
        raise
    cycle.prompt = prompt
    log.info(
        "decision: %s",
        f"{len(submissions)} submission(s)" if prompt else "no symbol to show, no LLM",
    )
    cycle.llm_output = {"submissions": [s.model_dump(mode="json") for s in submissions]}
    if messages:  # with nothing to show, the LLM is not called: no conversation
        cycle.llm_output["transcript"] = transcript(messages)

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
        decision.approved_direction = verdict.direction if verdict else target.direction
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
        log.info("planning orders, dry run" if dry_run else "sending orders")
        # The trades go into the cycle as they are done: if a later symbol fails, the
        # journal still has the ones that went out.
        _, notes = execute(
            trading,
            data,
            cycle_id,
            verdicts,
            signals,
            positions,
            equity,
            sleep,
            dry_run=dry_run,
            trades=cycle.orders,
        )
        # Each note starts with its symbol ("XLE: not easy to borrow, ...").
        for decision in cycle.decisions:
            mine = [n for n in notes if n.startswith(f"{decision.symbol}: ")]
            decision.risk_note = (
                "; ".join(filter(None, [decision.risk_note, *mine])) or None
            )


class CycleTimeout(BaseException):
    """The cycle ran past its time limit. A BaseException, like KeyboardInterrupt: the
    libraries Kelly calls catch Exception (an HTTP client may retry on a timeout), and
    must not swallow this one."""


@contextmanager
def time_limit(seconds: float) -> Iterator[None]:
    """Raise CycleTimeout in the code running after `seconds`, wherever it is blocked.

    The Alpaca SDK sets no timeout on its requests (D-014): a system alarm interrupts a
    call that hangs. It works in the program's main thread only, on macOS and Linux: the
    worker runs its cycles one after the other in its main thread (D-038).
    """

    def expired(signum: int, frame: FrameType | None) -> None:
        raise CycleTimeout(f"over the time limit of {seconds:g} s")

    previous = signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)  # no alarm left for later code
        signal.signal(signal.SIGALRM, previous)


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
