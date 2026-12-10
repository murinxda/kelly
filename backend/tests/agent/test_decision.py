from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from kelly.agent.decision import TargetPosition, Targets
from kelly.data.market_data import UNIVERSE
from kelly.journal import Decision


def long_spy(**changes: Any) -> dict[str, Any]:
    target = {
        "symbol": "SPY",
        "direction": "long",
        "size": 0.08,
        "confidence": 0.6,
        "rationale": "P(up) 0.58, median +0.3%, range 1.2%",
        "thesis": "Steady uptrend into CPI, forecast leans up.",
        "invalidation": 672.5,
        "target": 688.0,
        "horizon_hours": 7,
    }
    return target | changes


def flat(symbol: str) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "direction": "flat",
        "size": 0,
        "confidence": 0.5,
        "rationale": "P(up) 0.51: no edge",
    }


def test_long_short_and_flat_are_valid() -> None:
    TargetPosition(**long_spy())
    TargetPosition(**long_spy(direction="short", invalidation=688.0, target=672.5))
    TargetPosition(**flat("XLE"))


@pytest.mark.parametrize(
    "changes",
    [
        {"symbol": "TSLA"},  # not in the universe
        {"size": 0},  # a long of nothing
        {"size": 1.5},  # more than the whole equity
        {"invalidation": None},  # no stop
        {"horizon_hours": None},
        {"invalidation": 690.0},  # long with its stop above its target
        {"direction": "short"},  # short with its stop below its target
        {"direction": "flat"},  # flat with a size
        {"invalidation": "null"},  # a long with no stop, written as text
    ],
)
def test_inconsistent_target_is_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TargetPosition(**long_spy(**changes))


def test_flat_target_drops_its_thesis_levels_and_horizon() -> None:
    # Mistral in strict mode fills every key, often with the text "null" (D-048).
    for written in ("null", "Closed.", 672.5):
        levels = dict.fromkeys(
            ("thesis", "invalidation", "target", "horizon_hours"), written
        )
        target = TargetPosition.model_validate(flat("XLE") | levels)
        assert (target.thesis, target.invalidation, target.target) == (None, None, None)
        assert target.horizon_hours is None
    with pytest.raises(ValidationError):
        TargetPosition(**flat("XLE") | {"size": 0.05})  # a flat of something


def test_null_text_on_a_long_reads_as_none() -> None:
    # Here only the optional field may be "null": the rest of the long is complete.
    with pytest.raises(ValidationError, match="needs a size above 0, a thesis"):
        TargetPosition.model_validate(long_spy(horizon_hours="null"))


def test_book_needs_one_target_per_symbol() -> None:
    others = [flat(symbol) for symbol in UNIVERSE if symbol != "SPY"]

    Targets(targets=[long_spy(), *others])
    with pytest.raises(ValidationError):
        Targets(targets=others)  # SPY missing
    with pytest.raises(ValidationError):
        Targets(targets=[long_spy(), long_spy(), *others])  # SPY twice


def test_prices_are_exact_decimals() -> None:
    # As the LLM's JSON answer is read: a number gives the exact Decimal, no float error.
    target = TargetPosition.model_validate_json(
        '{"symbol": "SPY", "direction": "long", "size": 0.08, "confidence": 0.6,'
        ' "rationale": "P(up) 0.58", "thesis": "Uptrend.", "invalidation": 672.1,'
        ' "target": "688.0", "horizon_hours": 7}'
    )

    assert target.invalidation == Decimal("672.1")
    assert target.target == Decimal("688.0")


def test_prices_are_rounded_to_4_decimals() -> None:
    # A computed stop with more decimals than the journal keeps must not fail the cycle.
    target = TargetPosition(**long_spy(invalidation=672.12346, target="688.000049"))

    assert target.invalidation == Decimal("672.1235")
    assert target.target == Decimal("688.0000")


def test_price_that_is_not_a_number_is_refused() -> None:
    with pytest.raises(ValidationError, match="invalidation"):
        TargetPosition(**long_spy(invalidation="672.10 USD"))


def test_journal_decision_is_a_target_position() -> None:
    target = TargetPosition(**long_spy())

    decision = Decision.model_validate(target.model_dump())

    assert decision.thesis == target.thesis
    assert decision.invalidation == Decimal("672.5")
    assert decision.approved_size is None  # filled by the risk engine (step 6)
