from datetime import UTC, datetime
from typing import Literal

import pytest

from kelly.benchmark import compound, net_exposure, segments, traded_cycles
from kelly.journal import Cycle, Decision, make_engine, save_cycle


def decision(
    symbol: str, direction: Literal["long", "short", "flat"], size: float
) -> Decision:
    return Decision(
        symbol=symbol,
        direction=direction,
        size=size,
        confidence=0.6,
        rationale="r",
        approved_direction=direction,
        approved_size=size,
    )


def cycle(
    hour: int,
    equity: float,
    spy: float,
    decisions: list[Decision] | None = None,
    status: str = "done",
) -> Cycle:
    return Cycle(
        started_at=datetime(2026, 12, 9, hour, 20, tzinfo=UTC),
        status=status,
        inputs={"equity": equity, "signals": {"SPY": {"price": spy}}},
        decisions=decisions or [],
    )


def test_net_exposure_longs_minus_shorts() -> None:
    c = cycle(
        14,
        100_000,
        700,
        [
            decision("SPY", "long", 0.10),
            decision("XLE", "short", 0.04),
            decision("XLK", "flat", 0.0),
        ],
    )

    assert net_exposure(c) == pytest.approx(0.06)


def test_segments_compare_kelly_with_spy_at_its_exposure() -> None:
    first = cycle(14, 100_000, 700, [decision("QQQ", "long", 0.5)])
    second = cycle(16, 101_000, 707, [decision("QQQ", "flat", 0.0)])
    third = cycle(19, 100_500, 714)

    one, two = segments([first, second, third])

    # SPY +1%; Kelly 50% long: the benchmark makes +0.5%, Kelly made +1%.
    assert (one.exposure, one.spy) == (0.5, pytest.approx(0.01))
    assert one.benchmark == pytest.approx(0.005)
    assert one.kelly == pytest.approx(0.01)
    # Flat: the benchmark holds nothing, Kelly lost 0.495% (fees, a late fill...).
    assert two.benchmark == 0.0
    assert two.kelly == pytest.approx(100_500 / 101_000 - 1)


def test_segments_skip_a_cycle_without_spy() -> None:
    no_spy = cycle(16, 101_000, 707)
    no_spy.inputs["signals"] = {}

    assert segments([cycle(14, 100_000, 700), no_spy]) == []


def test_compound() -> None:
    assert compound([0.1, -0.1]) == pytest.approx(-0.01)
    assert compound([]) == 0.0


def test_traded_cycles_leaves_dry_runs_out() -> None:
    engine = make_engine("sqlite://")
    save_cycle(engine, cycle(14, 100_000, 700, status="dry_run"))
    save_cycle(engine, cycle(16, 100_000, 700, [decision("SPY", "long", 0.1)]))

    [c] = traded_cycles(engine)
    assert c.status == "done" and net_exposure(c) == pytest.approx(0.1)
