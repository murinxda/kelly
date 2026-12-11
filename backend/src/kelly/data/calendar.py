"""Known-future covariates: what is known in advance about every future hourly bar."""

from datetime import date, time, timedelta

import pandas as pd
from alpaca.trading.client import TradingClient
from alpaca.trading.models import Calendar
from alpaca.trading.requests import GetCalendarRequest

from kelly.settings import NEW_YORK

# Event dates are kept by hand: they change a few times a year and are published long in
# advance, so fetching them during a trading cycle would add a failure point for no gain.
# Both lists end with December 2026 and must be extended before 2027.
#
# FOMC rate decision days (statement at 14:00 New York): the second day of each meeting.
# Source: https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm (one table per
# year; next year's schedule is usually published in the summer). No API: copy the dates.
FOMC_DECISIONS = {
    date(2025, 1, 29), date(2025, 3, 19), date(2025, 5, 7), date(2025, 6, 18),
    date(2025, 7, 30), date(2025, 9, 17), date(2025, 10, 29), date(2025, 12, 10),
    date(2026, 1, 28), date(2026, 3, 18), date(2026, 4, 29), date(2026, 6, 17),
    date(2026, 7, 29), date(2026, 9, 16), date(2026, 10, 28), date(2026, 12, 9),
}  # fmt: skip

# CPI release days (08:30 New York, before the open). Sources:
# - past releases: https://www.bls.gov/bls/news-release/cpi.htm (the release date is in
#   each PDF name, cpi_MMDDYYYY.pdf);
# - upcoming releases: https://www.bls.gov/schedule/news_release/cpi.htm, or the
#   machine-readable calendar https://www.bls.gov/schedule/news_release/bls.ics.
# The October 2025 CPI was never published (government shutdown); later 2025 releases were
# delayed.
CPI_RELEASES = {
    date(2025, 1, 15), date(2025, 2, 12), date(2025, 3, 12), date(2025, 4, 10),
    date(2025, 5, 13), date(2025, 6, 11), date(2025, 7, 15), date(2025, 8, 12),
    date(2025, 9, 11), date(2025, 10, 24), date(2025, 12, 18),
    date(2026, 1, 13), date(2026, 2, 13), date(2026, 3, 11), date(2026, 4, 10),
    date(2026, 5, 12), date(2026, 6, 10), date(2026, 7, 14), date(2026, 8, 12),
    date(2026, 9, 11), date(2026, 10, 14), date(2026, 11, 10), date(2026, 12, 10),
}  # fmt: skip

# Earnings: per stock, the session its price reacts in (the ETFs report none). From each
# 8-K with item 2.02 at the SEC (`scripts/earnings_dates.py` prints them): results before
# the open (JPM, LLY, WMT, about 7:00) move that day's session, results after the close
# (AAPL, MSFT, NVDA, 16:05 to 16:30) the next one. LLY on 2025-01-14 is a revenue
# pre-announcement at 9:05, not a quarterly release: kept, it moved the price the same way.
# The next releases come from mid-January 2027: run the script again to add them (D-060).
EARNINGS_REACTIONS = {
    "AAPL": {
        date(2025, 1, 31), date(2025, 5, 2), date(2025, 8, 1), date(2025, 10, 31),
        date(2026, 1, 30), date(2026, 5, 1), date(2026, 7, 31), date(2026, 11, 3),
    },
    "MSFT": {
        date(2025, 1, 30), date(2025, 5, 1), date(2025, 7, 31), date(2025, 10, 30),
        date(2026, 1, 29), date(2026, 4, 30), date(2026, 7, 30), date(2026, 10, 29),
    },
    "NVDA": {
        date(2025, 2, 27), date(2025, 5, 29), date(2025, 8, 28), date(2025, 11, 20),
        date(2026, 2, 26), date(2026, 5, 21), date(2026, 8, 27), date(2026, 11, 18),
    },
    "JPM": {
        date(2025, 1, 15), date(2025, 4, 11), date(2025, 7, 15), date(2025, 10, 14),
        date(2026, 1, 13), date(2026, 4, 14), date(2026, 7, 14), date(2026, 10, 13),
    },
    "LLY": {
        date(2025, 1, 14), date(2025, 2, 6), date(2025, 5, 1), date(2025, 8, 7),
        date(2025, 10, 30), date(2026, 2, 4), date(2026, 4, 30), date(2026, 8, 5),
        date(2026, 10, 29),
    },
    "WMT": {
        date(2025, 2, 20), date(2025, 5, 15), date(2025, 8, 21), date(2025, 11, 20),
        date(2026, 2, 19), date(2026, 5, 21), date(2026, 8, 20), date(2026, 11, 19),
    },
}  # fmt: skip


def session_bar_starts(
    client: TradingClient, start: date, end: date
) -> pd.DatetimeIndex:
    """Start of every hourly bar of the regular session, in UTC.

    Uses Alpaca's market calendar, so holidays and early closes (13:00) are handled.
    Bars run from 9:00 New York to the last hour before the close, like get_hourly_bars.
    """
    days = client.get_calendar(GetCalendarRequest(start=start, end=end))
    starts = [
        pd.Timestamp(day.date) + pd.Timedelta(hours=hour)
        for day in days
        if isinstance(day, Calendar)
        for hour in range(9, day.close.hour)
    ]
    return pd.DatetimeIndex(starts).tz_localize(NEW_YORK).tz_convert("UTC")


def holiday_flags(
    client: TradingClient, start: date, end: date
) -> tuple[set[date], set[date]]:
    """Early-close days, and days before a market holiday, between start and end.

    Both come from Alpaca's market calendar, which lists only the days the market is open:
    a weekday missing from it is a holiday. A Friday before a Monday holiday counts as a
    day before a holiday (long weekend).
    """
    # One extra week, so the day after `end` is in the calendar too.
    request = GetCalendarRequest(start=start, end=end + timedelta(days=7))
    days = []
    for day in client.get_calendar(request):
        assert isinstance(day, Calendar)
        days.append(day)
    open_days = {day.date for day in days}
    early_closes = {day.date for day in days if day.close.time() < time(16)}
    before_holidays = {
        day.date
        for day in days
        if day.date <= end and next_weekday(day.date) not in open_days
    }
    return early_closes, before_holidays


def next_weekday(day: date) -> date:
    day += timedelta(days=1)
    while day.weekday() >= 5:  # Saturday or Sunday
        day += timedelta(days=1)
    return day


def known_covariates(
    bar_starts: pd.DatetimeIndex,
    early_closes: set[date],
    before_holidays: set[date],
    earnings: set[date] | None = None,
) -> pd.DataFrame:
    """One row per bar: session hour and weekday (numbers), and 0/1 flags for FOMC and
    CPI days, early-close days and days before a market holiday (from holiday_flags).
    With `earnings`, a stock's reaction sessions (EARNINGS_REACTIONS), also a flag on
    them; an ETF gets no such column, so its forecast is as before (D-060)."""
    local = bar_starts.tz_convert(NEW_YORK)
    days = [timestamp.date() for timestamp in local]
    covariates = pd.DataFrame(
        {
            "hour": local.hour,
            "weekday": local.day_of_week,
            "fomc_day": [int(day in FOMC_DECISIONS) for day in days],
            "cpi_day": [int(day in CPI_RELEASES) for day in days],
            "early_close": [int(day in early_closes) for day in days],
            "before_holiday": [int(day in before_holidays) for day in days],
        },
        index=bar_starts,
    )
    if earnings is not None:
        covariates["earnings_day"] = [int(day in earnings) for day in days]
    return covariates
