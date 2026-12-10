from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

import pandas as pd
import pytest

from kelly.journal.models import Decision
from kelly.risk.deadlines import deadline, expired_symbols, set_deadline

WEEKEND = pd.DatetimeIndex(
    # Friday 13:00 to 15:00 and Monday 9:00 to 11:00, New York (UTC-5 in December).
    [f"2026-12-04 {h}:00" for h in (18, 19, 20)]
    + [f"2026-12-07 {h}:00" for h in (14, 15, 16)],
    tz="UTC",
)


def test_deadline_counts_session_hours_only() -> None:
    # Opened Friday 13:30 New York, horizon 4 h: Friday 14:00 and 15:00, Monday 9:00
    # and 10:00. The weekend does not count.
    opened = datetime(2026, 12, 4, 18, 30, tzinfo=UTC)

    assert deadline(opened, 4, WEEKEND) == datetime(2026, 12, 7, 15, tzinfo=UTC)


def test_deadline_beyond_the_calendar_fails() -> None:
    opened = datetime(2026, 12, 4, 18, 30, tzinfo=UTC)

    with pytest.raises(ValueError, match="5 session hours"):
        deadline(opened, 6, WEEKEND)


def decision(
    symbol: str, direction: Literal["long", "short", "flat"], thesis: str | None = None
) -> Decision:
    held = direction != "flat"
    # A short's stop sits above its target, a long's below.
    stop, goal = (110, 90) if direction == "short" else (90, 110)
    return Decision(
        symbol=symbol,
        direction=direction,
        size=0.05 if held else 0,
        confidence=0.6,
        rationale="test",
        thesis=thesis,
        invalidation=Decimal(stop) if held else None,
        target=Decimal(goal) if held else None,
        horizon_hours=7 if held else None,
    )


# Session hours every hour, Tuesday 14:00 to Wednesday 21:00 UTC: enough for any horizon
# here (the calendar itself is tested above).
SESSIONS = pd.date_range("2026-12-08 14:00", periods=32, freq="h", tz="UTC")
NOW = datetime(2026, 12, 8, 15, 20, tzinfo=UTC)
LATER = datetime(2026, 12, 9, 12, tzinfo=UTC)


def held(direction: Literal["long", "short"]) -> Decision:
    thesis = decision("SPY", direction, "earlier thesis")
    thesis.expires_at = LATER
    return thesis


def test_an_opening_gets_a_deadline_from_its_horizon() -> None:
    spy = decision("SPY", "long", "new")

    set_deadline(spy, None, 0.0, False, NOW, SESSIONS)

    # Horizon 7 h: the 7th session hour after 15:20 starts at 22:00.
    assert spy.expires_at == datetime(2026, 12, 8, 22, tzinfo=UTC)


def test_keeping_a_position_carries_its_deadline() -> None:
    spy = decision("SPY", "long", "restated")

    set_deadline(spy, held("long"), 0.10, False, NOW, SESSIONS)

    assert spy.expires_at == LATER


def test_a_flip_gets_a_new_deadline() -> None:
    spy = decision("SPY", "short", "flipped")

    set_deadline(spy, held("long"), 0.10, False, NOW, SESSIONS)

    assert spy.expires_at == datetime(2026, 12, 8, 22, tzinfo=UTC)


def test_a_position_that_re_qualified_gets_a_new_deadline() -> None:
    spy = decision("SPY", "long", "still an edge")

    set_deadline(spy, held("long"), 0.10, True, NOW, SESSIONS)

    assert spy.expires_at == datetime(2026, 12, 8, 22, tzinfo=UTC)


def test_an_opening_after_a_refused_proposal_gets_its_own_deadline() -> None:
    # Last cycle Kelly proposed SPY long and the risk engine refused it: the journal has
    # that thesis, with its deadline, but there is no position. Opening now is new.
    spy = decision("SPY", "long", "new")

    set_deadline(spy, held("long"), 0.0, False, NOW, SESSIONS)

    assert spy.expires_at == datetime(2026, 12, 8, 22, tzinfo=UTC)


def test_flat_has_no_deadline() -> None:
    spy = decision("SPY", "flat")

    set_deadline(spy, held("long"), 0.10, False, NOW, SESSIONS)

    assert spy.expires_at is None


def test_expired_symbols() -> None:
    on_time, past, missing = held("long"), held("short"), held("long")
    past.expires_at = NOW
    missing.expires_at = None

    theses = {"SPY": on_time, "XLE": past, "NVDA": missing}

    # At its deadline exactly a position is expired; with none, it counts as expired.
    assert expired_symbols(theses, NOW, held=["SPY", "XLE", "NVDA"]) == {"XLE", "NVDA"}


def test_a_position_without_a_thesis_is_expired() -> None:
    # Kelly asked for flat but the close did not fill: the journal has no thesis for XLE,
    # yet the position is there. Without this it would never expire.
    theses = {"SPY": held("long")}

    assert expired_symbols(theses, NOW, held=["SPY", "XLE"]) == {"XLE"}
