from datetime import UTC, datetime
from unittest.mock import MagicMock

from alpaca.trading.client import TradingClient
from alpaca.trading.models import Calendar

from kelly.worker import NEW_YORK, cycle_times, next_cycle, wait_and_run


def session(day: str, close: str = "16:00") -> Calendar:
    return Calendar(date=day, open="09:30", close=close)


def new_york(day: str, at: str) -> datetime:
    return datetime.fromisoformat(f"{day}T{at}").replace(tzinfo=NEW_YORK)


def test_three_cycles_a_day_in_new_york_time() -> None:
    # December is UTC-5, July UTC-4: the cycles follow New York, not UTC.
    assert cycle_times([session("2026-12-08")]) == [
        datetime(2026, 12, 8, 15, 20, tzinfo=UTC),
        datetime(2026, 12, 8, 17, 20, tzinfo=UTC),
        datetime(2026, 12, 8, 20, 20, tzinfo=UTC),
    ]
    assert cycle_times([session("2026-07-08")])[0] == datetime(
        2026, 7, 8, 14, 20, tzinfo=UTC
    )


def test_early_close_skips_the_cycle_after_it() -> None:
    # The day after Thanksgiving closes at 13:00: no 15:20 cycle.
    times = cycle_times([session("2026-11-27", close="13:00")])

    assert [t.astimezone(NEW_YORK).strftime("%H:%M") for t in times] == [
        "10:20",
        "12:20",
    ]


def calendar_client(*days: Calendar) -> MagicMock:
    client = MagicMock(spec=TradingClient)
    client.get_calendar.return_value = list(days)
    return client


def test_after_the_last_cycle_waits_for_the_next_session() -> None:
    # Friday after 15:20: the next cycle is Monday's first (Alpaca lists no weekend).
    client = calendar_client(session("2026-12-11"), session("2026-12-14"))

    at = next_cycle(client, new_york("2026-12-11", "15:21"))

    assert at == new_york("2026-12-14", "10:20")


def test_started_late_waits_for_the_next_cycle() -> None:
    client = calendar_client(session("2026-12-08"))

    assert next_cycle(client, new_york("2026-12-08", "10:40")) == new_york(
        "2026-12-08", "12:20"
    )
    assert next_cycle(client, new_york("2026-12-08", "10:20")) == new_york(
        "2026-12-08", "10:20"
    )


def test_wait_and_run_sleeps_until_the_cycle() -> None:
    client = calendar_client(session("2026-12-08"))
    now = [new_york("2026-12-08", "10:00")]
    slept: list[float] = []
    ran: list[datetime] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] = new_york("2026-12-08", "10:20")

    def run(at: datetime) -> int:
        ran.append(at)
        return 1

    wait_and_run(client, run, clock=lambda: now[0], sleep=sleep)

    assert slept == [20 * 60]
    assert ran == [new_york("2026-12-08", "10:20")]
