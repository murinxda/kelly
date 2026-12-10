"""Risk engine: the LLM proposes, this code decides (D-005).

Plain functions with no I/O: they take the proposed targets and return what is approved,
with a note the agent can read for every change (D-022).
"""

from collections.abc import Collection, Mapping
from datetime import datetime
from typing import Literal

import pandas as pd
from pydantic import BaseModel

from kelly.agent.decision import TargetPosition
from kelly.risk.stops import trail_percent

MAX_POSITION = 0.15  # per symbol, fraction of equity
MAX_GROSS = 1.0  # sum of absolute positions: no leverage (D-003)
MAX_NET = 0.5  # longs minus shorts, either way
MIN_TRADE = 0.02  # a smaller change is skipped, except a close (D-026)
# How far p_up must be from 0.5 to open or add to a long or a short (D-023). In between,
# the forecast is close to a coin flip: the first real calls traded p_up 0.47 to 0.53.
MIN_EDGE = 0.05
MAX_LOSS = 0.05  # the initial stop is at most this far from the entry price (D-025)
# ...and at least this far: a closer stop would be hit by the next tick.
MIN_STOP_DISTANCE = 0.001
# Float sums are not exact (0.1 + 0.2 gives 0.30000000000000004): a book exactly at a
# limit must not be trimmed by a rounding error.
TOLERANCE = 1e-9


class Verdict(BaseModel):
    """What the risk engine kept of one target, and why it changed it."""

    symbol: str
    direction: str
    size: float  # proposed
    approved_size: float
    notes: list[str] = []
    stop_price: float | None = (
        None  # the initial stop, when the verdict opens a position
    )
    # The stop's distance from the price the risk engine reviewed, in percent (2.5 = 2.5%).
    # Execution places the trailing stop with this, never recomputed from the fill: a fill
    # away from the reviewed price would move the stop past the max loss checked here.
    trail_percent: float | None = None


def apply_limits(
    targets: list[TargetPosition],
    *,
    current: Mapping[str, float],
    market_open: bool,
    p_up: Mapping[str, float],
    expired: Collection[str],
    fixed: Mapping[str, float] | None = None,
) -> list[Verdict]:
    """Market hours, direction and minimum trade, then per-position cap, gross and net
    exposure.

    `current` holds the signed weights (market value / equity) of Kelly's positions now.
    While the market is closed every position is kept as it is (D-026). Opening, adding
    to or flipping into a position needs the forecast on its side (D-023). A position in
    `expired` is past its horizon: to stay, it must have that edge too, as if new (D-027).
    `fixed` holds the signed weights (market value / equity) of positions Kelly does not
    manage, outside the universe: they cannot be changed, but they count in the exposures.
    When gross exposure is too high, every position shrinks in the same proportion; when
    net exposure is, only the side in excess shrinks.
    """
    fixed = fixed or {}
    verdicts = [
        Verdict(
            symbol=t.symbol, direction=t.direction, size=t.size, approved_size=t.size
        )
        for t in targets
    ]

    if not market_open:
        for v in verdicts:
            hold(v, current.get(v.symbol, 0.0), "market closed")
        return verdicts

    for v in verdicts:
        if v.symbol in expired:
            check_direction(v, 0.0, p_up, "horizon passed, ")
        else:
            check_direction(v, current.get(v.symbol, 0.0), p_up)

    for v in verdicts:
        now = current.get(v.symbol, 0.0)
        # A close always goes through; the limits below can still trim a kept position.
        if signed(v) != 0 and 0 < abs(signed(v) - now) < MIN_TRADE - TOLERANCE:
            hold(v, now, f"change below {MIN_TRADE}")

    for v in verdicts:
        if v.approved_size > MAX_POSITION + TOLERANCE:
            cut(v, MAX_POSITION, f"at most {MAX_POSITION} per symbol")

    fixed_gross = sum(abs(w) for w in fixed.values())
    gross = sum(v.approved_size for v in verdicts) + fixed_gross
    if gross > MAX_GROSS + TOLERANCE:
        kelly_gross = gross - fixed_gross
        factor = max(0.0, MAX_GROSS - fixed_gross) / kelly_gross
        for v in verdicts:
            if v.approved_size > 0:
                cut(
                    v,
                    v.approved_size * factor,
                    f"gross exposure {gross:.4f} above {MAX_GROSS}",
                )

    net = sum(signed(v) for v in verdicts) + sum(fixed.values())
    if abs(net) > MAX_NET + TOLERANCE:
        side = "long" if net > 0 else "short"
        excess = abs(net) - MAX_NET
        side_total = sum(v.approved_size for v in verdicts if v.direction == side)
        if side_total > 0:
            # Never below 0: if the fixed positions alone break the limit, Kelly can
            # only take its own side to 0.
            factor = max(0.0, side_total - excess) / side_total
            for v in verdicts:
                if v.direction == side and v.approved_size > 0:
                    cut(
                        v,
                        v.approved_size * factor,
                        f"net exposure {net:+.4f} outside ±{MAX_NET}",
                    )

    # The trims can leave an opening or an add smaller than the minimum trade (0.10 cut to
    # 0.008): skipped too. Not a trim's reduction, which lowers risk (D-026). Skipping
    # lowers gross exposure but moves net: only if net stays within its limit.
    for v in verdicts:
        now = current.get(v.symbol, 0.0)
        target = signed(v)
        adds = abs(target) > abs(now) and target * now >= 0
        if adds and abs(target - now) < MIN_TRADE - TOLERANCE:
            net = sum(signed(x) for x in verdicts) + sum(fixed.values())
            if abs(net - target + now) <= MAX_NET + TOLERANCE:
                hold(v, now, f"change below {MIN_TRADE} after the limits")
    return verdicts


def check_direction(
    v: Verdict, now: float, p_up: Mapping[str, float], why: str = ""
) -> None:
    """Refuse what opens, adds to or flips into a side the forecast does not favour.

    Keeping or reducing a position needs no edge: the band is about opening (D-023). A
    refused add keeps the position as it is; a refused opening or flip goes flat, since
    the agent asked to leave the side it held.
    """
    target = signed(v)
    if abs(target) <= abs(now) and target * now >= 0:
        return  # kept, reduced or closed
    edge = p_up[v.symbol]
    if (target > 0 and edge >= 0.5 + MIN_EDGE) or (
        target < 0 and edge <= 0.5 - MIN_EDGE
    ):
        return
    side_now = target * now > 0
    hold(
        v,
        now if side_now else 0.0,
        f"{why}p_up {edge:.4f} gives no edge for a {v.direction}",
    )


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


def signed(v: Verdict) -> float:
    return -v.approved_size if v.direction == "short" else v.approved_size


def hold(v: Verdict, weight: float, reason: str) -> None:
    """Keep the current position: the verdict takes its side and size (D-026)."""
    # Going flat, the reason alone reads best: "approved flat. market closed."
    v.notes.append(f"kept at {weight:+.4f}: {reason}" if weight else reason)
    v.direction = "long" if weight > 0 else "short" if weight < 0 else "flat"
    v.approved_size = abs(weight)


def cut(v: Verdict, size: float, reason: str) -> None:
    v.notes.append(f"cut from {v.approved_size:.4f} to {size:.4f}: {reason}")
    v.approved_size = size


class Stop(BaseModel):
    """Where a new position's initial stop goes; no price means the position is refused."""

    price: float | None
    note: str


def initial_stop(
    direction: Literal["long", "short"],
    entry: float,
    forecast: pd.DataFrame,
    horizon_hours: int,
    invalidation: float,
) -> Stop:
    """The initial stop of a new position: beyond the forecast's noise, within the max loss.

    The noise is the forecast's 80% range at the position's horizon (the last forecast hour
    if the horizon is longer): a long's stop goes below the 10% quantile, a short's above
    the 90%. The agent's invalidation level is kept when it falls between the noise and
    the max loss, and moved to the nearer bound otherwise. When the noise alone is wider
    than the max loss, the position is refused: a smaller size would not change the loss
    per share (D-025).
    """
    at_horizon = forecast.iloc[min(horizon_hours, len(forecast)) - 1]
    if direction == "long":
        max_loss = entry * (1 - MAX_LOSS)
        noise = min(float(at_horizon[0.1]), entry)
        if noise < max_loss:
            return Stop(price=None, note=refusal(noise, entry))
        stop = min(max(invalidation, max_loss), noise)
    else:
        max_loss = entry * (1 + MAX_LOSS)
        noise = max(float(at_horizon[0.9]), entry)
        if noise > max_loss:
            return Stop(price=None, note=refusal(noise, entry))
        stop = max(min(invalidation, max_loss), noise)
    if abs(stop / entry - 1) < MIN_STOP_DISTANCE - TOLERANCE:
        # The forecast puts almost all its noise on the winning side: no room for a stop.
        return Stop(
            price=None,
            note=f"refused: stop {stop:.2f} within {MIN_STOP_DISTANCE:.1%} of the entry "
            f"price {entry:.2f}",
        )
    # The agent sees prices to the cent: an invalidation within half a cent of a bound is
    # the agent placing it on that bound, not a level to move (and "moved from 717.45 to
    # 717.45" would read as nonsense).
    if abs(stop - invalidation) < 0.005:
        return Stop(
            price=invalidation,
            note=f"stop at the agent's invalidation {invalidation:.2f}",
        )
    bound = "the forecast noise" if stop == noise else f"the max loss of {MAX_LOSS}"
    return Stop(
        price=stop, note=f"invalidation {invalidation:.2f} moved to {stop:.2f}: {bound}"
    )


def refusal(noise: float, entry: float) -> str:
    return (
        f"refused: the forecast noise reaches {noise:.2f}, "
        f"{abs(noise / entry - 1):.1%} from the entry price {entry:.2f}, "
        f"beyond the max loss of {MAX_LOSS:.0%}"
    )


def review_book(
    targets: list[TargetPosition],
    *,
    current: Mapping[str, float],
    market_open: bool,
    p_up: Mapping[str, float],
    expired: Collection[str],
    entries: Mapping[str, float],
    forecasts: Mapping[str, pd.DataFrame],
    fixed: Mapping[str, float] | None = None,
) -> list[Verdict]:
    """The risk engine's whole verdict on a book: initial stops, then the limits.

    An opening or a flip gets its initial stop first (`entries` holds each symbol's last
    price). One the stop refuses goes to 0 before the limits, so the room it would have
    taken goes to the others; on a flip, that closes the position held. An add keeps the
    trailing stop it has (D-025).
    """
    stops: dict[str, Stop] = {}
    sized = []
    for t in targets:
        now = current.get(t.symbol, 0.0)
        side = 1 if t.direction == "long" else -1
        # An opening or a flip: nothing held on the target's side yet.
        if market_open and t.direction != "flat" and now * side <= 0:
            assert t.horizon_hours is not None and t.invalidation is not None
            stops[t.symbol] = initial_stop(
                t.direction,
                entries[t.symbol],
                forecasts[t.symbol],
                t.horizon_hours,
                float(t.invalidation),
            )
            if stops[t.symbol].price is None:
                t = t.model_copy(update={"size": 0.0})
        sized.append(t)

    verdicts = apply_limits(
        sized,
        current=current,
        market_open=market_open,
        p_up=p_up,
        expired=expired,
        fixed=fixed,
    )
    for t, v in zip(targets, verdicts, strict=True):
        stop = stops.get(t.symbol)
        if stop is None:
            continue
        if stop.price is None:
            v.size = t.size  # what the agent asked, before the refusal
            v.direction = "flat"
            v.notes.insert(0, stop.note)
        elif v.approved_size > 0 and v.direction == t.direction:
            v.stop_price = stop.price
            v.trail_percent = trail_percent(entries[t.symbol], stop.price)
            v.notes.append(stop.note)
    return verdicts


def verdict_text(targets: list[TargetPosition], verdicts: list[Verdict]) -> str:
    """The verdict as the agent reads it: one line per symbol, what it asked, what was
    approved and why (D-022)."""
    lines = []
    for t, v in zip(targets, verdicts, strict=True):
        asked = f"{t.direction} {t.size:.4f}" if t.direction != "flat" else "flat"
        approved = (
            f"{v.direction} {v.approved_size:.4f}" if v.direction != "flat" else "flat"
        )
        if approved == asked:
            line = f"{t.symbol}: {asked} accepted."
        else:
            line = f"{t.symbol}: asked {asked}, approved {approved}."
        if v.notes:
            line += " " + "; ".join(v.notes) + "."
        lines.append(line)
    return "\n".join(lines)
