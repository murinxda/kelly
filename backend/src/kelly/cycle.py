"""One cycle: data, forecast, decision, risk, orders, all saved in the journal."""

import json
import logging
import signal
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import FrameType
from typing import TYPE_CHECKING, Any

from alpaca.data.historical import StockHistoricalDataClient
from alpaca.trading.client import TradingClient
from mistralai.client import Mistral
from sqlalchemy import Engine

from kelly.agent.llm import ToolContext, decide_book, transcript
from kelly.data.calendar import session_bar_starts
from kelly.execution.broker import (
    get_account,
    get_positions,
    market_is_open,
    weights,
)
from kelly.execution.execute import execute
from kelly.execution.orders import (
    filled_stops,
    missed_orders,
)
from kelly.forecast.pipeline import forecast_record, forecast_universe
from kelly.journal.models import (
    Cycle,
    CycleInputs,
    Decision,
    RecordedPosition,
    is_stop,
)
from kelly.journal.queries import journaled, latest_theses, save_cycle
from kelly.journal.render import decision_change
from kelly.risk.deadlines import expired_symbols, set_deadline
from kelly.settings import NEW_YORK, UNIVERSE

if TYPE_CHECKING:  # the API imports this module and must not load torch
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
    """Run one cycle and return its journal id (D-037).

    Saved as running first: its id goes in the order ids, and a crash stays visible. Any
    error or TIME_LIMIT ends it as failed (D-014, D-038); the next cycle starts afresh
    from Alpaca's positions. A dry run sends nothing and never counts as theses (D-039).
    """
    # Set, not lazy: once saved, the cycle leaves its session and could not load them.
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
        # Once orders went out, its decisions stand as theses (D-038). An order sent
        # just before the time limit may be missing: Alpaca is asked (D-056).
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
    """The cycle in a few log lines: approved decisions with notes, then orders."""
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
    """The cycle's steps. Decisions are saved before any order, so every order has its
    decision in the journal."""
    # The market's date, not the machine's: from Paris after 18:00 it is already tomorrow.
    today = now.astimezone(NEW_YORK).date()
    signals, forecasts = forecast_universe(trading, data, forecaster, today)
    log.info("forecast: %d symbols", len(signals))
    equity = get_account(trading).equity
    book_read_at = datetime.now(UTC)
    positions = get_positions(trading)
    # Stops filled since the last cycle, for the benchmark (D-055). Bookkeeping only: if
    # Alpaca fails here, the next cycle reads them.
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
    cycle.inputs = CycleInputs(
        signals=json.loads(signals.to_json(orient="index", date_format="iso")),
        positions=[RecordedPosition(**p.model_dump()) for p in positions],
        equity=equity,
        book_read_at=book_read_at,
        market_open=market_open,
        expired=sorted(expired),
        forecasts=forecast_record(forecasts),
    ).model_dump(mode="json")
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
        # A failed decision is when the conversation helps most (D-047). The prompt is the
        # second message, after the system prompt.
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

    # One decision per symbol: proposed, approved, and its deadline.
    verdicts = submissions[-1].verdicts if submissions else []
    by_symbol = {v.symbol: v for v in verdicts}
    current = weights(positions, equity)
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
            current.get(target.symbol, 0.0),
            target.symbol in expired,
            now,
            session_starts,
        )
        cycle.decisions.append(decision)
    save_cycle(engine, cycle)

    if market_open and verdicts:
        log.info("planning orders, dry run" if dry_run else "sending orders")
        # Filled as they go: a later failure still journals the trades that went out.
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
    """The cycle ran past its time limit. A BaseException, like KeyboardInterrupt, so
    libraries that catch Exception cannot swallow it."""


@contextmanager
def time_limit(seconds: float) -> Iterator[None]:
    """Raise CycleTimeout after `seconds`, wherever the code is blocked.

    The Alpaca SDK has no request timeout (D-014), so a system alarm interrupts it. Main
    thread only, on macOS and Linux: where the worker runs its cycles (D-038).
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
