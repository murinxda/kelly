"""Objects many tests build: a test spells out only the values it checks."""

from decimal import Decimal
from typing import Literal

from kelly.agent.decision import TargetPosition
from kelly.journal.models import Decision
from kelly.risk.engine import Verdict


def target(
    symbol: str,
    direction: Literal["long", "short", "flat"],
    size: float = 0.05,
    thesis: str = "test thesis",
) -> TargetPosition:
    """A valid target: a long or short with a 7-hour horizon and its stop 10% away."""
    if direction == "flat":
        return TargetPosition(
            symbol=symbol, direction="flat", size=0, confidence=0.5, rationale="test"
        )
    # A short's stop sits above its target, a long's below.
    stop, goal = (110, 90) if direction == "short" else (90, 110)
    return TargetPosition(
        symbol=symbol,
        direction=direction,
        size=size,
        confidence=0.6,
        rationale="test",
        thesis=thesis,
        invalidation=Decimal(stop),
        target=Decimal(goal),
        horizon_hours=7,
    )


def decision(
    symbol: str,
    direction: Literal["long", "short", "flat"],
    thesis: str = "test thesis",
) -> Decision:
    """The journal's row for target()."""
    return Decision(**target(symbol, direction, thesis=thesis).model_dump())


def verdict(symbol: str, weight: float, trail: float | None = None) -> Verdict:
    """A verdict approving a signed weight: negative is a short."""
    direction = "long" if weight > 0 else "short" if weight < 0 else "flat"
    return Verdict(
        symbol=symbol,
        direction=direction,
        size=abs(weight),
        approved_size=abs(weight),
        trail_percent=trail,
    )
