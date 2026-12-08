"""Risk engine: the LLM proposes, this code decides (D-005).

Plain functions with no I/O: they take the proposed targets and return what is approved,
with a note the agent can read for every change (D-022).
"""

from collections.abc import Mapping

from pydantic import BaseModel

from kelly.decision import TargetPosition

MAX_POSITION = 0.15  # per symbol, fraction of equity
MAX_GROSS = 1.0  # sum of absolute positions: no leverage (D-003)
MAX_NET = 0.5  # longs minus shorts, either way
MIN_TRADE = 0.02  # a smaller change is skipped, except a close (D-026)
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


def apply_limits(
    targets: list[TargetPosition],
    *,
    current: Mapping[str, float],
    market_open: bool,
    fixed: Mapping[str, float] | None = None,
) -> list[Verdict]:
    """Market hours and minimum trade, then per-position cap, gross and net exposure.

    `current` holds the signed weights (market value / equity) of Kelly's positions now.
    While the market is closed every position is kept as it is (D-026).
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
        now = current.get(v.symbol, 0.0)
        # A close always goes through; the limits below can still trim a kept position.
        if signed(v) != 0 and abs(signed(v) - now) < MIN_TRADE - TOLERANCE:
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
    return verdicts


def signed(v: Verdict) -> float:
    return -v.approved_size if v.direction == "short" else v.approved_size


def hold(v: Verdict, weight: float, reason: str) -> None:
    """Keep the current position: the verdict takes its side and size (D-026)."""
    v.notes.append(f"kept at {weight:+.4f}: {reason}")
    v.direction = "long" if weight > 0 else "short" if weight < 0 else "flat"
    v.approved_size = abs(weight)


def cut(v: Verdict, size: float, reason: str) -> None:
    v.notes.append(f"cut from {v.approved_size:.4f} to {size:.4f}: {reason}")
    v.approved_size = size
