from datetime import date
from itertools import pairwise

import pandas as pd

from kelly.experiments.earnings.dates import EARNINGS_REACTIONS, earnings_day
from kelly.settings import UNIVERSE


def test_earnings_day_flags_the_reaction_session() -> None:
    # NVIDIA reported after the close on Tuesday 2026-11-17: the price reacts on the 18th.
    # 10:00 New York on the 17th, 18th and 19th.
    bar_starts = pd.DatetimeIndex(
        ["2026-11-17 15:00", "2026-11-18 15:00", "2026-11-19 15:00"], tz="UTC"
    )

    def flags(symbol: str) -> list[int]:
        covariate = earnings_day(EARNINGS_REACTIONS[symbol], bar_starts)
        assert list(covariate.index) == list(bar_starts)
        return covariate["earnings_day"].tolist()

    assert flags("NVDA") == [0, 1, 0]
    assert flags("WMT") == [0, 0, 1]  # before the open on the 19th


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
