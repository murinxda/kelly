"""Rationale check: does every number Kelly cites appear in what it was given?

The system prompt asks Kelly to "cite the numbers you used, exactly as given". For each
decision the LLM wrote, every decimal number in its rationale and thesis is looked up in
what Kelly saw that cycle: the system prompt, the cycle's prompt and every tool result in
its conversation (D-047), the risk engine's verdicts included. A number is supported when
some given number rounds to it (0.4348 is supported by 0.43477), sign aside: "0.0019
below the price" cites a median_return of -0.0019, and a Unicode minus (−0.0019) is not
read as one. Not checked:
- integers (hours, counts, years: too common to tell a citation from a coincidence);
- percentages (Kelly computes them, e.g. a target 1.6% below the price);
- quantile labels (q0.10) and Kelly's own outputs in the same decision (size,
  confidence, invalidation, target), which it states rather than cites;
- rationales written by code ("Set by code: ...").
Run: `uv run python -m kelly.evaluation.rationale_check` (reads DATABASE_URL's journal).
"""

import json
import re
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import Engine
from sqlalchemy.orm import selectinload
from sqlmodel import Session, col, select

from kelly.agent.llm import SYSTEM_PROMPT
from kelly.journal import Cycle, Decision

# A decimal number not glued to a letter, a digit or a dot before it (so not q0.10), and
# not followed by a digit or "%" (so not a percentage).
CITED = re.compile(r"(?<![\w.])-?\d+\.\d+(?![\d%])")
# Every number in what Kelly saw, integers included (a cited 722.40 matches a given 722.4).
GIVEN = re.compile(r"-?\d+(?:\.\d+)?")


def cited_numbers(text: str) -> list[str]:
    """The decimal numbers a text cites, as written, in order."""
    return CITED.findall(text)


def given_numbers(cycle: Cycle) -> set[Decimal]:
    """Every number Kelly saw in a cycle: system prompt, prompt and tool results."""
    texts = [SYSTEM_PROMPT, cycle.prompt or ""]
    for message in (cycle.llm_output or {}).get("transcript", []):
        if message.get("role") == "tool":
            content = message.get("content")
            texts.append(content if isinstance(content, str) else json.dumps(content))
    return {Decimal(n) for text in texts for n in GIVEN.findall(text)}


def is_supported(cited: str, given: set[Decimal]) -> bool:
    """True when some given number, rounded to the cited number's decimals, equals it,
    sign aside."""
    value = abs(Decimal(cited))
    step = Decimal(1).scaleb(value.as_tuple().exponent)  # type: ignore[arg-type]
    return any(abs(abs(g) - value) <= step / 2 for g in given)


@dataclass
class Unsupported:
    cycle: int
    symbol: str
    number: str
    text: str  # the sentence around it


def own_outputs(decision: Decision) -> set[Decimal]:
    """What Kelly decides in this decision: it states these, it does not cite them."""
    values = [
        decision.size,
        decision.confidence,
        decision.invalidation,
        decision.target,
    ]
    return {Decimal(str(v)) for v in values if v is not None}


def check_decision(
    decision: Decision, given: set[Decimal]
) -> tuple[int, list[Unsupported]]:
    """How many numbers the decision cites (its own outputs left out), and the ones that
    nothing Kelly saw supports."""
    if decision.rationale.startswith("Set by code"):
        return 0, []
    own = own_outputs(decision)
    checked, unsupported = 0, []
    for text in (decision.rationale, decision.thesis or ""):
        for number in cited_numbers(text):
            if Decimal(number) in own:
                continue
            checked += 1
            if not is_supported(number, given):
                start = text.find(number)
                context = text[max(0, start - 60) : start + len(number) + 20]
                unsupported.append(
                    Unsupported(
                        decision.cycle_id or 0, decision.symbol, number, context
                    )
                )
    return checked, unsupported


def checked_cycles(engine: Engine) -> list[Cycle]:
    """Every cycle whose decisions came from the LLM, with its conversation kept (D-047),
    oldest first, decisions loaded."""
    with Session(engine) as session:
        cycles = session.exec(
            select(Cycle)
            .order_by(col(Cycle.started_at))
            .options(selectinload(Cycle.decisions))  # type: ignore[arg-type]
        ).all()
    return [c for c in cycles if c.decisions and (c.llm_output or {}).get("transcript")]


def check_cycles(cycles: list[Cycle]) -> tuple[int, list[Unsupported]]:
    """Numbers checked and unsupported ones, over every decision of every cycle."""
    checked, unsupported = 0, []
    for cycle in cycles:
        given = given_numbers(cycle)
        for decision in cycle.decisions:
            n, missing = check_decision(decision, given)
            checked += n
            unsupported += missing
    return checked, unsupported


if __name__ == "__main__":
    from kelly.journal import make_engine
    from kelly.settings import get_settings

    cycles = checked_cycles(make_engine(get_settings().database_url))
    checked, unsupported = check_cycles(cycles)
    if not checked:
        raise SystemExit("No cited number to check yet (D-047).")
    share = 1 - len(unsupported) / checked
    print(
        f"{len(cycles)} cycles, {checked} cited numbers, {share:.1%} found in what Kelly"
        f" saw, {len(unsupported)} not found\n"
    )
    for u in unsupported:
        print(f"cycle {u.cycle} {u.symbol}: {u.number} in “…{u.text}…”")
