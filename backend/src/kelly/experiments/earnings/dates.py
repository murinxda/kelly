"""Earnings release dates of Kelly's stocks, as the session the price reacts in (D-060),
and the `earnings_day` flag the ablation gives Timestral: rejected by its rule (D-061)."""

from datetime import date

import pandas as pd

from kelly.settings import NEW_YORK

# Per stock, the session its price reacts in (the ETFs report none). From each 8-K with
# item 2.02 at the SEC (`python -m kelly.experiments.earnings.sec` prints them): results before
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


def earnings_day(reactions: set[date], bar_starts: pd.DatetimeIndex) -> pd.DataFrame:
    """A known-future covariate: 1 on the bars of a reaction session, else 0."""
    days = bar_starts.tz_convert(NEW_YORK).date
    return pd.DataFrame(
        {"earnings_day": [int(day in reactions) for day in days]}, index=bar_starts
    )
