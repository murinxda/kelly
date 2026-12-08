from decimal import Decimal
from typing import Literal

import pytest

from kelly.decision import TargetPosition
from kelly.market_data import UNIVERSE
from kelly.risk import MAX_GROSS, MAX_NET, Verdict, apply_limits


def target(
    symbol: str, direction: Literal["long", "short", "flat"], size: float
) -> TargetPosition:
    if direction == "flat":
        return TargetPosition(
            symbol=symbol, direction="flat", size=0, confidence=0.5, rationale="r"
        )
    stop, goal = (110, 90) if direction == "short" else (90, 110)
    return TargetPosition(
        symbol=symbol,
        direction=direction,
        size=size,
        confidence=0.6,
        rationale="r",
        thesis="t",
        invalidation=Decimal(stop),
        target=Decimal(goal),
        horizon_hours=7,
    )


def by_symbol(verdicts: list[Verdict]) -> dict[str, Verdict]:
    return {v.symbol: v for v in verdicts}


def gross(verdicts: list[Verdict]) -> float:
    return sum(v.approved_size for v in verdicts)


def net(verdicts: list[Verdict]) -> float:
    return sum(
        -v.approved_size if v.direction == "short" else v.approved_size
        for v in verdicts
    )


def test_book_within_limits_is_unchanged() -> None:
    verdicts = apply_limits(
        [
            target("SPY", "long", 0.10),
            target("XLE", "short", 0.05),
            target("XLV", "flat", 0),
        ]
    )

    assert [(v.approved_size, v.notes) for v in verdicts] == [
        (0.10, []),
        (0.05, []),
        (0, []),
    ]


def test_position_capped_at_15_percent() -> None:
    [nvda] = apply_limits([target("NVDA", "short", 0.25)])

    assert nvda.approved_size == 0.15
    assert nvda.notes == ["cut from 0.2500 to 0.1500: at most 0.15 per symbol"]


def test_gross_exposure_shrinks_every_position_alike() -> None:
    # 8 positions at 0.15: gross 1.2, net 0.3 (5 longs, 3 shorts).
    targets = [target(s, "long", 0.15) for s in UNIVERSE[:5]] + [
        target(s, "short", 0.15) for s in UNIVERSE[5:8]
    ]

    verdicts = apply_limits(targets)

    assert gross(verdicts) == pytest.approx(MAX_GROSS)
    assert {round(v.approved_size, 6) for v in verdicts} == {0.125}
    assert "gross exposure 1.2000 above 1.0" in verdicts[0].notes[0]


def test_net_exposure_shrinks_only_the_side_in_excess() -> None:
    # Longs 0.6, shorts 0.05: net 0.55, above 0.5 by 0.05.
    targets = [target(s, "long", 0.15) for s in UNIVERSE[:4]] + [
        target("NVDA", "short", 0.05)
    ]

    verdicts = by_symbol(apply_limits(targets))

    assert net(list(verdicts.values())) == pytest.approx(MAX_NET)
    assert verdicts["SPY"].approved_size == pytest.approx(0.1375)
    assert verdicts["NVDA"].approved_size == 0.05  # the short side is untouched
    assert verdicts["NVDA"].notes == []


def test_positions_outside_the_universe_count() -> None:
    # Kelly cannot change a TSLA long at 0.45 of equity, but it uses net exposure.
    verdicts = apply_limits([target("SPY", "long", 0.10)], fixed={"TSLA": 0.45})

    [spy] = verdicts
    assert spy.approved_size == pytest.approx(0.05)
    assert "net exposure +0.5500 outside ±0.5" in spy.notes[0]


def test_fixed_positions_alone_above_the_limit_take_kelly_to_zero() -> None:
    [spy] = apply_limits([target("SPY", "long", 0.10)], fixed={"TSLA": 0.60})

    assert spy.approved_size == 0  # never negative: Kelly does not flip to compensate


def test_rounding_error_at_a_limit_is_not_trimmed() -> None:
    # A book at exactly 1.0 gross, off by a float rounding error.
    targets = [target(s, "long", 0.15) for s in UNIVERSE[:3]] + [
        target(s, "short", 0.15) for s in UNIVERSE[3:6]
    ]
    targets.append(target(UNIVERSE[6], "long", 0.1 + 1e-12))

    assert all(v.notes == [] for v in apply_limits(targets))
