"""Risk engine: the LLM proposes, this code decides (D-005). No I/O; every change
carries a note the agent reads (D-022)."""

from collections.abc import Collection, Mapping
from typing import Literal

import pandas as pd
from pydantic import BaseModel

from kelly.agent.decision import TargetPosition
from kelly.risk.stops import trail_percent

MAX_POSITION = 0.15  # per symbol, fraction of equity
MAX_GROSS = 1.0  # sum of absolute positions: no leverage (D-003)
MAX_NET = 0.5  # longs minus shorts, either way
MIN_TRADE = 0.02  # a smaller change is skipped, except a close (D-026)
# How far p_up must be from 0.5 to open or add (D-023): the first live calls traded
# coin flips, p_up 0.47 to 0.53.
MIN_EDGE = 0.05
LONG_MIN = 0.5 + MIN_EDGE  # p_up from which a long may open: 0.55
SHORT_MAX = 0.5 - MIN_EDGE  # p_up up to which a short may open: 0.45
MAX_LOSS = 0.05  # the initial stop's farthest distance from entry (D-025)
MIN_STOP_DISTANCE = 0.001  # closer, the next tick would hit it
TOLERANCE = 1e-9  # so a book exactly at a limit is not trimmed by float rounding


class Verdict(BaseModel):
    """What the risk engine kept of one target, and why."""

    symbol: str
    direction: str
    size: float  # proposed
    approved_size: float
    notes: list[str] = []
    stop_price: float | None = None  # set when the verdict opens a position
    # In percent of the reviewed price. Execution uses it as is: recomputed from the
    # fill, the stop could land past the max loss checked here.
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
    """Market hours, direction, minimum trade, then the position, gross and net limits.

    `current` and `fixed` are signed weights: Kelly's positions, and those outside the
    universe it cannot change but that count in the exposures. An `expired` position
    must show an edge again to stay (D-027). Gross shrinks every position alike; net
    shrinks only the side in excess.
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
    kelly_gross = sum(v.approved_size for v in verdicts)
    gross = kelly_gross + fixed_gross
    # With Kelly flat there is nothing to shrink, however much the fixed positions hold.
    if gross > MAX_GROSS + TOLERANCE and kelly_gross > 0:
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
            # Never below 0: Kelly does not flip to offset the fixed positions.
            factor = max(0.0, side_total - excess) / side_total
            for v in verdicts:
                if v.direction == side and v.approved_size > 0:
                    cut(
                        v,
                        v.approved_size * factor,
                        f"net exposure {net:+.4f} outside ±{MAX_NET}",
                    )

    # A trim can leave an opening below the minimum trade: skipped too, if net allows.
    # A trimmed reduction still goes: it lowers risk (D-026).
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
    """Refuse an opening, add or flip the forecast does not favour (D-023). Keeping or
    reducing needs no edge. A refused add keeps the position; a refused flip goes flat."""
    target = signed(v)
    if abs(target) <= abs(now) and target * now >= 0:
        return  # kept, reduced or closed
    edge = p_up[v.symbol]
    if edge_side(edge) == ("long" if target > 0 else "short"):
        return
    side_now = target * now > 0
    hold(
        v,
        now if side_now else 0.0,
        f"{why}p_up {edge:.4f} gives no edge for a {v.direction}",
    )


def edge_side(p_up: float) -> Literal["long", "short"] | None:
    """The side p_up favours enough to open on (D-023), or None."""
    if p_up >= LONG_MIN:
        return "long"
    if p_up <= SHORT_MAX:
        return "short"
    return None


def signed(v: Verdict) -> float:
    return -v.approved_size if v.direction == "short" else v.approved_size


def hold(v: Verdict, weight: float, reason: str) -> None:
    """Keep the current position: the verdict takes its side and size (D-026)."""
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
    """A new position's stop: beyond the forecast's noise, within the max loss (D-025).

    The noise is the 80% range at the horizon. The agent's invalidation is kept between
    the two bounds, else moved to the nearer one. Noise wider than the max loss refuses
    the position: a smaller size would not change the loss per share.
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
        return Stop(
            price=None,
            note=f"refused: stop {stop:.2f} within {MIN_STOP_DISTANCE:.1%} of the entry "
            f"price {entry:.2f}",
        )
    # Within half a cent, the agent put it on the bound: not "moved from 717.45 to 717.45".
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
    """Initial stops, then the limits. A position its stop refuses goes to 0 first,
    leaving its room to the others. An add keeps its trailing stop (D-025)."""
    stops: dict[str, Stop] = {}
    sized = []
    for t in targets:
        now = current.get(t.symbol, 0.0)
        side = 1 if t.direction == "long" else -1
        # An opening or a flip: nothing held on the target's side yet.
        if market_open and t.direction != "flat" and now * side <= 0:
            if t.horizon_hours is None or t.invalidation is None:
                raise ValueError(f"{t.symbol}: an opening needs a horizon and a stop")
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
    """One line per symbol for the agent: asked, approved, and why (D-022)."""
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
