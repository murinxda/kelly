"""The worker: runs Kelly's cycles on schedule, one after the other (D-040).

A plain loop in its own process, next to the API: it loads Timestral once, sleeps until the
next cycle, runs it, and starts again. The cycles run in its main thread, where the time
limit's alarm works (D-038).

    uv run python -m kelly.worker [--dry-run] [--once]
"""

import argparse
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from datetime import time as clock_time
from zoneinfo import ZoneInfo

from alpaca.trading.client import TradingClient
from alpaca.trading.models import Calendar, Clock
from alpaca.trading.requests import GetCalendarRequest

NEW_YORK = ZoneInfo("America/New_York")
# New York times. 10:20 is the first moment the 9:00 bar is complete in the SIP feed, 15
# minutes delayed (D-015); 15:20 leaves 40 minutes for the orders before the close.
CYCLE_TIMES = (clock_time(10, 20), clock_time(12, 20), clock_time(15, 20))
RETRY_SECONDS = 5 * 60  # after the schedule could not be read
# A cycle that failed before sending any order runs again once, this long after (D-056),
# if the market stays open long enough after that for its orders: 30 minutes, about what
# the 15:20 cycle has.
RERUN_SECONDS = 5 * 60
RERUN_MARGIN = timedelta(minutes=30)

log = logging.getLogger(__name__)


def cycle_times(days: list[Calendar]) -> list[datetime]:
    """Every cycle on these session days, in UTC. A time at or past the day's close is
    skipped (13:00 on an early close): the cycle could send no order and would still cost
    a call to the LLM."""
    times = []
    for day in days:
        close = day.close.replace(tzinfo=NEW_YORK)  # Alpaca gives New York times
        for at in CYCLE_TIMES:
            start = datetime.combine(day.date, at, tzinfo=NEW_YORK)
            if start < close:
                times.append(start.astimezone(UTC))
    return times


def next_cycle(trading: TradingClient, now: datetime) -> datetime:
    """The next cycle at or after `now`, from Alpaca's calendar (holidays and early closes
    included). A worker started late waits for the next one: it does not catch up."""
    today = now.astimezone(NEW_YORK).date()
    days = trading.get_calendar(
        GetCalendarRequest(start=today, end=today + timedelta(days=10))
    )
    later = [
        at
        for at in cycle_times([d for d in days if isinstance(d, Calendar)])
        if at >= now
    ]
    # Ten days without a session would be a calendar error, not a long holiday (D-014).
    assert later, f"no cycle in Alpaca's calendar in the 10 days from {today}"
    return later[0]


def time_to_rerun(trading: TradingClient, now: datetime) -> bool:
    """Whether the market is open now and stays open RERUN_MARGIN more, from Alpaca's
    clock (early closes included)."""
    clock = trading.get_clock()
    # An unexpected answer is no reason to trade: it raises, and the worker waits (D-014).
    assert isinstance(clock, Clock)
    return clock.is_open and clock.next_close - now >= RERUN_MARGIN


def wait_and_run(
    trading: TradingClient,
    run: Callable[[datetime], str],
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Sleep until the next cycle, then run it. `run` returns the cycle's status.

    A cycle that failed before sending any order changed nothing at Alpaca: it runs again
    once, RERUN_SECONDS later, if the market is still open long enough (D-056). One that
    failed after orders does not: the next cycle starts from the positions it left.
    """
    at = next_cycle(trading, clock())
    log.info("next cycle at %s", at.astimezone(NEW_YORK))
    sleep(max(0.0, (at - clock()).total_seconds()))
    if run(clock()) != "failed":
        return
    sleep(RERUN_SECONDS)
    if time_to_rerun(trading, clock()):
        log.info("the cycle failed before any order: running it again")
        run(clock())
    else:
        log.info("the cycle failed before any order; too late to run it again")


def main() -> None:
    # Imported here: they load Timestral and the API clients, which the tests do not need.
    from mistralai.client import Mistral

    from kelly.agent.llm import RETRY
    from kelly.cycle import run_cycle
    from kelly.data.market_data import make_data_client
    from kelly.execution.broker import make_client
    from kelly.forecast.timestral import load_forecaster
    from kelly.journal import load_cycle, make_engine
    from kelly.settings import Settings

    parser = argparse.ArgumentParser(description="Run Kelly's cycles on schedule.")
    parser.add_argument(
        "--dry-run", action="store_true", help="everything but sending orders (D-039)"
    )
    parser.add_argument(
        "--once", action="store_true", help="run one cycle now, then stop (for testing)"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    settings = Settings()
    trading = make_client(settings)
    data = make_data_client(settings)
    forecaster = load_forecaster()  # once: about 1.4 GB, ten seconds to load
    mistral = Mistral(
        api_key=settings.mistral_api_key.get_secret_value(), retry_config=RETRY
    )
    engine = make_engine(settings.database_url)

    def run(now: datetime) -> str:
        cycle_id = run_cycle(
            trading, data, forecaster, mistral, engine, now, dry_run=args.dry_run
        )
        return load_cycle(engine, cycle_id).status

    if args.once:
        run(datetime.now(UTC))
        return
    log.info("worker started%s", " (dry run)" if args.dry_run else "")
    while True:
        try:
            wait_and_run(trading, run)
        except Exception:
            # A cycle journals its own errors: this is the schedule failing to be read.
            log.exception("could not schedule the next cycle; retrying")
            time.sleep(RETRY_SECONDS)


if __name__ == "__main__":
    main()
