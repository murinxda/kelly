from datetime import date, datetime
from unittest.mock import MagicMock

import pandas as pd
from alpaca.trading.client import TradingClient
from alpaca.trading.models import Calendar

from kelly.known_future import known_covariates, session_bar_starts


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

    covariates = known_covariates(bar_starts)

    assert covariates["hour"].tolist() == [10, 10, 10]
    assert covariates["weekday"].tolist() == [2, 3, 4]
    assert covariates["fomc_day"].tolist() == [1, 0, 0]
    assert covariates["cpi_day"].tolist() == [0, 1, 0]
