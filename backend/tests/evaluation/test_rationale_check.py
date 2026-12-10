from datetime import UTC, datetime
from decimal import Decimal

from kelly.evaluation.rationale_check import (
    check_cycles,
    check_decision,
    checked_cycles,
    cited_numbers,
    given_numbers,
    is_supported,
)
from kelly.journal.models import Cycle, Decision
from kelly.journal.queries import make_engine, save_cycle


def test_cited_numbers_skips_integers_percentages_and_labels() -> None:
    text = "p_up 0.4348, target q0.10 709.43 (-1.6%), 7 hours, median_return -0.0017."

    assert cited_numbers(text) == ["0.4348", "709.43", "-0.0017"]


def test_is_supported_by_rounding_only() -> None:
    given = {Decimal("0.43477"), Decimal("722.4")}

    assert is_supported("0.4348", given)  # rounded to 4 decimals
    assert is_supported("722.40", given)  # the same number with a trailing zero
    assert not is_supported("0.4347", given)  # 0.43477 rounds to 0.4348
    assert not is_supported("0.51", given)


def test_is_supported_sign_aside() -> None:
    # "0.0017 below the price" cites a median_return of -0.0017; so does "−0.0017" with a
    # Unicode minus, which the regex reads as 0.0017.
    given = {Decimal("-0.0017")}

    assert is_supported("0.0017", given)
    assert cited_numbers("median_return −0.0017") == ["0.0017"]
    assert is_supported("-0.0017", {Decimal("0.0017")})


def cycle(rationale: str, tool_result: str = "SPY p_up 0.4348") -> Cycle:
    decision = Decision(
        symbol="SPY",
        direction="short",
        size=0.05,
        confidence=0.6,
        rationale=rationale,
        thesis="Skewed lower: median_return -0.0017.",
        invalidation=Decimal("731.36"),
        target=Decimal("709.43"),
        horizon_hours=7,
    )
    return Cycle(
        started_at=datetime(2026, 12, 9, 14, 20, tzinfo=UTC),
        status="done",
        prompt="SPY: price 721.29, median_return -0.0017",
        llm_output={"transcript": [{"role": "tool", "content": tool_result}]},
        decisions=[decision],
    )


def test_given_numbers_reads_the_prompt_and_tool_results() -> None:
    given = given_numbers(cycle("x"))

    assert {Decimal("721.29"), Decimal("-0.0017"), Decimal("0.4348")} <= given


def test_check_decision_flags_what_nothing_supports() -> None:
    c = cycle("p_up 0.4348 on price 721.29, size 0.05, target 709.43; skew 0.0123.")

    checked, unsupported = check_decision(c.decisions[0], given_numbers(c))

    # 0.4348, 721.29 and 0.0123 in the rationale, -0.0017 in the thesis; size and target
    # are Kelly's own outputs, not citations.
    assert checked == 4
    assert [u.number for u in unsupported] == ["0.0123"]
    assert "skew 0.0123" in unsupported[0].text


def test_rationales_written_by_code_are_not_checked() -> None:
    c = cycle("Set by code: p_up 0.5115 is between 0.45 and 0.55.")

    assert check_decision(c.decisions[0], given_numbers(c)) == (0, [])


def test_checked_cycles_needs_decisions_and_a_conversation() -> None:
    engine = make_engine("sqlite://")
    without = cycle("p_up 0.4348.")
    without.llm_output = {}
    save_cycle(engine, without)
    save_cycle(engine, cycle("p_up 0.4348 and 0.9999."))

    cycles = checked_cycles(engine)
    checked, unsupported = check_cycles(cycles)

    assert len(cycles) == 1
    assert checked == 3  # 0.4348 and 0.9999, -0.0017 in the thesis
    assert [u.number for u in unsupported] == ["0.9999"]
