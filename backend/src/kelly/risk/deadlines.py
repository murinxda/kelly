"""Deadlines: when a position's horizon passes and it must re-qualify (D-027).

Plain functions with no I/O, like the rest of the risk engine: the cycle reads the theses
from the journal and the positions from Alpaca, and these say which positions are past
their deadline and what deadline each new decision gets.
"""

from collections.abc import Collection, Mapping
from datetime import datetime

import pandas as pd

from kelly.journal.models import Decision


def deadline(
    start: datetime, horizon_hours: int, session_starts: pd.DatetimeIndex
) -> datetime:
    """When a position's horizon passes: the start of its `horizon_hours`-th session hour
    after `start`. Counted in session hours, like the forecast: nights, weekends and
    holidays do not count (`session_starts` comes from Alpaca's calendar)."""
    later = session_starts[session_starts > pd.Timestamp(start)]
    if len(later) < horizon_hours:
        # A calendar too short would make a deadline up (D-014).
        raise ValueError(f"calendar has {len(later)} session hours after {start}")
    return later[horizon_hours - 1].to_pydatetime()


def expired_symbols(
    theses: Mapping[str, Decision], now: datetime, held: Collection[str]
) -> set[str]:
    """The symbols whose thesis is past its deadline: to stay, they must re-qualify (D-027).

    A thesis with no deadline counts as expired, rather than as never expiring; so does a
    position in `held` with no thesis at all (a close that did not fill, or held while the
    market was closed): it has lost its reason to exist.
    """
    past = {
        symbol
        for symbol, thesis in theses.items()
        if thesis.expires_at is None or now >= thesis.expires_at
    }
    return past | (set(held) - set(theses))


def set_deadline(
    decision: Decision,
    thesis: Decision | None,
    weight: float,
    expired: bool,
    started_at: datetime,
    session_starts: pd.DatetimeIndex,
) -> None:
    """Give a decision its deadline (D-027).

    `thesis` is the symbol's latest thesis in the journal, and `weight` the signed weight
    Kelly holds now (from the broker). Keeping a position on the same side carries its
    deadline; an opening, a flip, or a position past its deadline that re-qualified gets a
    new one, from this cycle and its horizon. The journal records proposals, not fills:
    a thesis the risk engine refused has no position behind it, so `weight` decides
    whether there is a position to keep, not the thesis.
    """
    side = 1 if decision.direction == "long" else -1
    if decision.direction == "flat":
        decision.expires_at = None
    elif (
        weight * side > 0
        and thesis is not None
        and thesis.direction == decision.direction
        and thesis.expires_at is not None
        and not expired
    ):
        decision.expires_at = thesis.expires_at
    else:
        if decision.horizon_hours is None:  # Targets requires one for a long or short
            raise ValueError(f"{decision.symbol}: a position needs a horizon")
        decision.expires_at = deadline(
            started_at, decision.horizon_hours, session_starts
        )
