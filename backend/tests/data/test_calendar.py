from datetime import date, datetime
from itertools import pairwise
from unittest.mock import MagicMock

import pandas as pd
from alpaca.trading.client import TradingClient
from alpaca.trading.models import Calendar

from kelly.data.calendar import (
    EARNINGS_REACTIONS,
    holiday_flags,
    known_covariates,
    session_bar_starts,
)
from kelly.settings import UNIVERSE


def trading_day(day: date, close_hour: int) -> MagicMock:
    close = datetime(day.year, day.month, day.day, close_hour)
    return MagicMock(spec=Calendar, date=day, close=close)


def test_session_bar_starts_handles_early_close() -> None:
    client = MagicMock(spec=TradingClient)
    client.get_calendar.return_value = [
        trading_day(date(2026, 12, 23), 16),  # normal day: 9:00 to 15:00
        trading_day(date(2026, 12, 24), 13),  # early close: 9:00 to 12:00
    ]

    starts = session_bar_starts(client, date(2026, 12, 23), date(2026, 12, 24))

    assert len(starts) == 7 + 4
    # 9:00 New York in winter is 14:00 UTC.
    assert starts[0] == pd.Timestamp("2026-12-23 14:00", tz="UTC")
    assert starts[-1] == pd.Timestamp("2026-12-24 17:00", tz="UTC")


def test_known_covariates_flags_fomc_and_cpi_days() -> None:
    # Wednesday 2026-12-09 (FOMC decision) and Thursday 2026-12-10 (CPI), at 10:00 New York.
    bar_starts = pd.DatetimeIndex(
        ["2026-12-09 15:00", "2026-12-10 15:00", "2026-12-11 15:00"], tz="UTC"
    )

    covariates = known_covariates(
        bar_starts, early_closes={date(2026, 12, 11)}, before_holidays=set()
    )

    assert covariates["hour"].tolist() == [10, 10, 10]
    assert covariates["weekday"].tolist() == [2, 3, 4]
    assert covariates["fomc_day"].tolist() == [1, 0, 0]
    assert covariates["cpi_day"].tolist() == [0, 1, 0]
    assert covariates["early_close"].tolist() == [0, 0, 1]
    assert covariates["before_holiday"].tolist() == [0, 0, 0]
    assert "earnings_day" not in covariates  # no symbol given


def test_known_covariates_flag_the_earnings_reaction_session() -> None:
    # NVIDIA reported after the close on Tuesday 2026-11-17: the price reacts on the 18th.
    # 10:00 New York on the 17th, 18th and 19th.
    bar_starts = pd.DatetimeIndex(
        ["2026-11-17 15:00", "2026-11-18 15:00", "2026-11-19 15:00"], tz="UTC"
    )

    def earnings(symbol: str) -> list[int]:
        flags = known_covariates(bar_starts, set(), set(), symbol)["earnings_day"]
        return flags.tolist()

    assert earnings("NVDA") == [0, 1, 0]
    assert earnings("WMT") == [0, 0, 1]  # before the open on the 19th
    assert earnings("SPY") == [0, 0, 0]  # an ETF reports none


def test_holiday_flags_christmas_week() -> None:
    # Christmas 2026 is a Friday: the market closes at 13:00 on Thursday 24 and is shut on
    # Friday 25, so the calendar jumps from Thursday 24 to Monday 28.
    client = MagicMock(spec=TradingClient)
    client.get_calendar.return_value = [
        trading_day(date(2026, 12, 23), 16),
        trading_day(date(2026, 12, 24), 13),
        trading_day(date(2026, 12, 28), 16),
        trading_day(date(2026, 12, 29), 16),
    ]

    early_closes, before_holidays = holiday_flags(
        client, date(2026, 12, 23), date(2026, 12, 28)
    )

    assert early_closes == {date(2026, 12, 24)}
    assert before_holidays == {date(2026, 12, 24)}
    # The calendar is read one week past `end`, to know the day after it.
    request = client.get_calendar.call_args.args[0]
    assert request.end == date(2027, 1, 4)


def test_holiday_flags_long_weekend() -> None:
    # Martin Luther King Day 2027 is Monday 18 January: Friday 15 is before a holiday.
    client = MagicMock(spec=TradingClient)
    client.get_calendar.return_value = [
        trading_day(date(2027, 1, 14), 16),
        trading_day(date(2027, 1, 15), 16),
        trading_day(date(2027, 1, 19), 16),
    ]

    _, before_holidays = holiday_flags(client, date(2027, 1, 14), date(2027, 1, 15))

    assert before_holidays == {date(2027, 1, 15)}


def test_earnings_for_the_stocks_only() -> None:
    etfs = {"SPY", "QQQ", "XLK", "XLF", "XLE", "XLV"}
    assert set(EARNINGS_REACTIONS) == set(UNIVERSE) - etfs


def test_earnings_reactions_are_weekdays_about_a_quarter_apart() -> None:
    for symbol, days in EARNINGS_REACTIONS.items():
        ordered = sorted(days)
        assert all(day.weekday() < 5 for day in ordered), symbol
        # Four releases a year: never two within three weeks (LLY's pre-announcement
        # of 2025-01-14 comes 23 days before its release), never a gap over four months.
        gaps = [(b - a).days for a, b in pairwise(ordered)]
        assert 21 <= min(gaps) and max(gaps) <= 120, symbol
        # From January 2025 to November 2026: the backtest's window and its context.
        assert ordered[0] <= date(2025, 2, 27) and ordered[-1] >= date(2026, 10, 13)
