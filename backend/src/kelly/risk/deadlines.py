"""When a position's horizon passes and it must re-qualify (D-027). No I/O."""

from collections.abc import Collection, Mapping
from datetime import datetime

import pandas as pd

from kelly.journal.models import Decision


def deadline(
    start: datetime, horizon_hours: int, session_starts: pd.DatetimeIndex
) -> datetime:
    """The start of the `horizon_hours`-th session hour after `start`: counted in session
    hours, like the forecast."""
    later = session_starts[session_starts > pd.Timestamp(start)]
    if len(later) < horizon_hours:
        # A calendar too short would make a deadline up (D-014).
        raise ValueError(f"calendar has {len(later)} session hours after {start}")
    return later[horizon_hours - 1].to_pydatetime()


def expired_symbols(
    theses: Mapping[str, Decision], now: datetime, held: Collection[str]
) -> set[str]:
    """Symbols past their deadline (D-027). A position without a thesis or deadline
    counts as expired: it has lost its reason to exist."""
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
    """Give a decision its deadline (D-027): kept on the same side, new otherwise.
    `weight` (Alpaca's), not the thesis, says whether a position exists: the journal
    records proposals, not fills."""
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
