"""Kelly's decision: Mistral Large 4 with tools, ending with `submit_targets`.

The prompt holds the positions with their theses and the new opportunities; tools give a
symbol's full forecast and recent decisions. Each submission gets the risk engine's
verdict back; after at most two revisions, the last verdict is executed (D-022).
"""

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

import pandas as pd
from mistralai.client import Mistral
from mistralai.client.models import (
    AssistantMessage,
    Function,
    Tool,
    ToolMessage,
)
from mistralai.client.utils import BackoffStrategy, RetryConfig
from mistralai.extra import response_format_from_pydantic_model
from pydantic import BaseModel
from sqlalchemy import Engine

from kelly.agent.decision import TargetPosition, Targets
from kelly.execution.broker import Position, weights
from kelly.forecast.pipeline import HORIZON
from kelly.journal.models import Decision
from kelly.journal.queries import latest_theses, recent_cycles
from kelly.risk.engine import (
    LONG_MIN,
    MAX_GROSS,
    MAX_LOSS,
    MAX_NET,
    MAX_POSITION,
    SHORT_MAX,
    Verdict,
    edge_side,
    review_book,
    verdict_text,
)
from kelly.settings import NEW_YORK, UNIVERSE, Settings

log = logging.getLogger(__name__)

# Dated, not "-latest": cycles stay comparable and replayable over the week.
MODEL = "mistral-large-4-0"
# Low but not zero: steady decisions, yet several samples can measure consistency.
TEMPERATURE = 0.3
MAX_ROUNDS = 8  # tool rounds, submissions included; past this the cycle fails
MAX_SUBMISSIONS = 3  # one proposal, two revisions (D-022)
# Targets in Mistral's strict mode, from Mistral's own helper.
TARGETS_SCHEMA = cast(dict[str, Any], response_format_from_pydantic_model(Targets))[
    "json_schema"
]["schema"]
MAX_RECENT_CYCLES = 5  # for the recent-decisions tool: context at a bounded cost
# Mistral's SDK retries nothing by default. A chat call changes nothing on Mistral's
# side, so a 429, 5xx or lost connection is retried with backoff for up to 2 minutes.
RETRY = RetryConfig(
    "backoff",
    BackoffStrategy(
        initial_interval=1000, max_interval=30_000, exponent=2, max_elapsed_time=120_000
    ),
    retry_connection_errors=True,
)


def make_mistral(settings: Settings) -> Mistral:
    """The Mistral client, with the retries above."""
    return Mistral(
        api_key=settings.mistral_api_key.get_secret_value(), retry_config=RETRY
    )


SYSTEM_PROMPT = f"""\
You are Kelly, an autonomous trader running a long/short book on a paper account.

Each cycle you get, per symbol, signals from Timestral, a time-series forecasting model,
for the price {HORIZON} session hours ahead, one line per symbol with each value named.
They are measured from price, the live price now:
- median_price: the median forecast price at the horizon.
- median_return: median_price against the live price (0.004 = +0.4%).
- p_up: probability that the price ends above the live price.
- range_width: width of the 80% forecast range, relative to the live price. Wider means
  less certain.

Decide a target position for every symbol shown: long, short or flat, with a size as a
fraction of equity. Closing a position is a flat target. The symbols come in two sections:
- Your positions: each with the thesis, invalidation level and target you gave, and its
  deadline.
  Keep, reduce or close each one, judged on its thesis.
- New opportunities: symbols with an edge that you do not hold. Open only what the
  forecast supports.
- Open or add to a long only if p_up is at least {LONG_MIN:.2f}, a short only if
  p_up is at most {SHORT_MAX:.2f}. In between, the forecast is close to a coin flip:
  open nothing. You are shown only the symbols outside that band, plus those you hold; the
  others are set flat for you. Size by conviction and by uncertainty: smaller when the
  range is wide.
- This band is about opening, not closing: a position you hold may be kept at the same or
  a smaller size while p_up is in the band, until its deadline, if its thesis still holds
  and its invalidation level has not been reached. Close it when the thesis no longer
  holds, not because p_up moved into the band.
- For each long or short, give a thesis, an invalidation level (the price that proves the
  thesis wrong; it becomes the stop), a target price and a horizon in session hours.
  Take the target from the forecast's prices (median_price, or a quantile from the
  forecast tool), as given.
  A flat target has size 0 and leaves these null (JSON null, not the text "null").
- A position's deadline is set when you open it, from its horizon: keeping it does not
  move it. Past the deadline, the code keeps the position only if p_up is outside the band
  on its side, and closes it otherwise; if kept, it gets a new deadline from the horizon
  you give.
- In the rationale, cite the numbers you used, exactly as given.
- To keep a position, ask for it again: restate its thesis and say what changed since.
- A risk engine enforces these limits after you: at most {MAX_POSITION} per symbol, gross
  exposure (sum of sizes) at most {MAX_GROSS}, net exposure (longs minus shorts) between
  -{MAX_NET} and {MAX_NET}. It also sets each new position's stop, beyond the forecast's
  noise and at most {MAX_LOSS:.0%} from the entry price, and refuses a position whose noise
  is wider than that. Propose sizes you would accept as final, within these limits.
- End by calling submit_targets, with one target per symbol shown. It returns the risk
  engine's verdict: what it approved, cut or refused, and why. If the verdict changes your
  view, revise and submit again, at most {MAX_SUBMISSIONS - 1} times, and say in the
  rationale what you changed and why. When the verdict suits you, end your turn without
  another call: the risk engine's version of your last submission is executed.
"""


def build_prompt(
    signals: pd.DataFrame,
    positions: list[Position],
    theses: dict[str, Decision],
    equity: float,
    now: datetime,
) -> str:
    """The prompt's two sections: positions held, with thesis and signals, then the new
    opportunities."""
    held = signals.index.isin([p.symbol for p in positions])
    return (
        f"Time: {now.isoformat(timespec='minutes')}\n"
        f"Equity: {equity:.2f}\n\n"
        "## Your positions: keep, reduce or close each, judged on its thesis\n"
        f"{positions_text(positions, theses, equity)}\n\n"
        f"Their signals ({HORIZON} session hours ahead):\n{table(signals[held])}\n\n"
        "## New opportunities: symbols with an edge that you do not hold\n"
        f"Signals ({HORIZON} session hours ahead):\n{table(signals[~held])}\n"
    )


# Shown to the agent, each by name: a wide table let it read last_close as the live
# price and a value from the next column (D-064). last_bar and last_close stay journaled.
PROMPT_SIGNALS = ["price", "median_price", "median_return", "p_up", "range_width"]


def table(signals: pd.DataFrame) -> str:
    """One line per symbol, every value named: `SPY: price 700.5250, p_up 0.5844...`."""
    lines = [
        f"- {symbol}: "
        + ", ".join(f"{name} {row[name]:.4f}" for name in PROMPT_SIGNALS)
        for symbol, row in signals.iterrows()
    ]
    return "\n".join(lines) or "none"


def positions_text(
    positions: list[Position], theses: dict[str, Decision], equity: float
) -> str:
    """One line per position with its thesis. Alpaca's positions are the truth: a thesis
    whose position is gone (stop hit) is dropped."""
    lines = []
    for p in positions:
        line = (
            f"- {p.symbol}: {p.side} {abs(p.qty):g} shares,"
            f" {p.market_value / equity:+.4f} of equity."
        )
        thesis = theses.get(p.symbol)
        if thesis is None:
            line += (
                " No thesis: your last decision was flat, or the close did not fill."
            )
        else:
            line += (
                f" Thesis ({thesis.direction}): {thesis.thesis} Invalidation"
                f" {thesis.invalidation}, target {thesis.target}, {deadline_text(thesis)}"
            )
        lines.append(line)
    return "\n".join(lines) or "none"


def deadline_text(thesis: Decision) -> str:
    if thesis.expires_at is None:
        return "no deadline: it must re-qualify now."
    return f"deadline {thesis.expires_at.isoformat(timespec='minutes')}."


@dataclass
class ToolContext:
    """What the tools and the risk engine read beyond the signals and positions."""

    forecasts: dict[str, pd.DataFrame]
    engine: Engine
    market_open: bool
    expired: set[str]  # positions past their deadline (D-027)


class Submission(BaseModel):
    """One call to submit_targets and the risk engine's verdict on it, for the journal."""

    # A list, not Targets: Targets would check it again against the whole universe,
    # while a submission covers only the symbols shown.
    targets: list[TargetPosition]
    verdicts: list[Verdict]


TOOLS = [
    Tool(
        function=Function(
            name="get_forecast",
            description=f"Full Timestral forecast of one symbol: the price quantiles for"
            f" each of the next {HORIZON} session hours.",
            parameters={
                "type": "object",
                "properties": {"symbol": {"type": "string", "enum": list(UNIVERSE)}},
                "required": ["symbol"],
            },
        )
    ),
    Tool(
        function=Function(
            name="get_recent_decisions",
            description="Your decisions in the last completed cycles, newest first.",
            parameters={
                "type": "object",
                "properties": {
                    "cycles": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_RECENT_CYCLES,
                    }
                },
                "required": ["cycles"],
            },
        )
    ),
    Tool(
        function=Function(
            name="submit_targets",
            description="Submit your target positions, one per symbol shown. Returns"
            " the risk engine's verdict.",
            parameters=TARGETS_SCHEMA,
            strict=True,
        )
    ),
]


def forecast_text(context: ToolContext, symbol: str) -> str:
    if symbol not in context.forecasts:
        return f"Unknown symbol {symbol}. Choose one of {list(context.forecasts)}."
    forecast = context.forecasts[symbol]
    table = forecast.set_axis([f"+{step}h" for step in forecast.index]).set_axis(
        [f"q{level:.2f}" for level in forecast.columns], axis="columns"
    )
    return f"{symbol}, price quantiles per hour ahead:\n" + table.to_string(
        float_format="{:.2f}".format
    )


def recent_decisions_text(context: ToolContext, cycles: int) -> str:
    count = max(1, min(cycles, MAX_RECENT_CYCLES))
    blocks = []
    for cycle in recent_cycles(context.engine, count):
        lines = [f"Cycle at {cycle.started_at.isoformat(timespec='minutes')}:"]
        for d in cycle.decisions:
            lines.append(
                f"- {d.symbol}: {d.direction} {d.size:.2f}, confidence"
                f" {d.confidence:.2f}. {d.rationale}"
            )
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) or "No completed cycle yet."


def tool_arguments(arguments: dict[str, Any] | str) -> Any:
    """Mistral sends arguments as a JSON string or already parsed."""
    return json.loads(arguments) if isinstance(arguments, str) else arguments


def run_tool(context: ToolContext, name: str, arguments: dict[str, Any] | str) -> str:
    """Run one tool call. A malformed call gets an error text the model can correct: a
    tool sends no order, so failing the cycle would protect nothing."""
    try:
        args = tool_arguments(arguments)
        if name == "get_forecast":
            symbol = str(args["symbol"])
        elif name == "get_recent_decisions":
            cycles = int(args["cycles"])
        else:
            raise ValueError(f"unknown tool {name}")
    except (ValueError, KeyError, TypeError) as error:
        return (
            f"Invalid call to {name}: {error!r}. The tools are get_forecast(symbol)"
            " and get_recent_decisions(cycles)."
        )
    if name == "get_forecast":
        return forecast_text(context, symbol)
    return recent_decisions_text(context, cycles)


def submit(
    arguments: dict[str, Any] | str,
    symbols: list[str],
    review: Callable[[list[TargetPosition]], list[Verdict]],
    submissions: list[Submission],
) -> str:
    """Review one submission and return the verdict. An invalid book is sent back and
    not counted (D-014)."""
    if len(submissions) >= MAX_SUBMISSIONS:
        return "No submission left: your last verdict is final."
    try:
        args = tool_arguments(arguments)
        # The book must cover exactly the symbols shown in the prompt.
        targets = Targets.model_validate(args, context={"symbols": symbols})
    except ValueError as error:  # a ValidationError or bad JSON
        return f"Invalid submission, not counted: {error}. Submit again."
    verdicts = review(targets.targets)
    submissions.append(Submission(targets=targets.targets, verdicts=verdicts))
    left = MAX_SUBMISSIONS - len(submissions)
    if left == 0:
        return verdict_text(targets.targets, verdicts) + "\nNo revision left: final."
    return verdict_text(targets.targets, verdicts) + (
        f"\nTo accept this verdict, end your turn. To revise, submit again ({left} left)."
    )


def decide(
    client: Mistral,
    prompt: str,
    context: ToolContext,
    symbols: list[str],
    review: Callable[[list[TargetPosition]], list[Verdict]],
    messages: list[Any] | None = None,
) -> list[Submission]:
    """Let the model call tools until it submits and accepts a verdict; return every
    submission. An answer without one gets one reminder. `messages` collects the
    conversation for the journal (D-047)."""
    if messages is None:
        messages = []
    messages += [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]
    submissions: list[Submission] = []
    reminded = False
    for _ in range(MAX_ROUNDS):
        response = client.chat.complete(
            model=MODEL, messages=messages, tools=TOOLS, temperature=TEMPERATURE
        )
        message = response.choices[0].message if response.choices else None
        if message is None:
            raise ValueError(f"Mistral returned no message: {response}")
        if not message.tool_calls:
            messages.append(AssistantMessage(content=message.content))
            if submissions:
                return submissions  # it accepts the last verdict
            if reminded:
                raise ValueError("Mistral ended without submitting its targets")
            reminded = True
            messages.append(
                {"role": "user", "content": "End by calling submit_targets."}
            )
            continue
        # Keep Mistral's tool calls in the conversation, then answer each one.
        messages.append(
            AssistantMessage(content=message.content, tool_calls=message.tool_calls)
        )
        for call in message.tool_calls:
            name, arguments = call.function.name, call.function.arguments
            if name == "submit_targets":
                result = submit(arguments, symbols, review, submissions)
            else:
                result = run_tool(context, name, arguments)
            messages.append(
                ToolMessage(tool_call_id=call.id, name=name, content=result)
            )
        if len(submissions) == MAX_SUBMISSIONS:
            return submissions  # no revision left: nothing more to ask
    raise RuntimeError(f"Mistral still calling tools after {MAX_ROUNDS} rounds")


def transcript(messages: list[Any]) -> list[dict[str, Any]]:
    """The conversation for the journal (D-047), minus the two prompts it already has."""
    return [
        m if isinstance(m, dict) else m.model_dump(mode="json") for m in messages[2:]
    ]


def shown_symbols(signals: pd.DataFrame, positions: list[Position]) -> list[str]:
    """Symbols with an edge (D-023) or a position: the rule is code, not prompt."""
    held = {p.symbol for p in positions}
    return [
        str(symbol)
        for symbol, p_up in signals["p_up"].items()
        if edge_side(p_up) is not None or symbol in held
    ]


def no_edge(symbol: str, p_up: float) -> TargetPosition:
    """The flat target the code sets for a symbol not shown to the LLM."""
    return TargetPosition(
        symbol=symbol,
        direction="flat",
        size=0,
        confidence=0,
        rationale=f"Set by code: p_up {p_up:.4f} is between {SHORT_MAX:.2f} and"
        f" {LONG_MIN:.2f}, no edge, and no position held (D-023).",
    )


def decide_book(
    client: Mistral,
    signals: pd.DataFrame,
    positions: list[Position],
    equity: float,
    now: datetime,
    context: ToolContext,
    messages: list[Any] | None = None,
) -> tuple[str | None, Targets, list[Submission]]:
    """The whole book: the LLM decides the symbols shown, the code sets the rest flat.
    With nothing to show, the LLM is not called."""
    # Outside the universe (opened by hand): no forecast, so no valid target. Left aside.
    for p in positions:
        if p.symbol not in UNIVERSE:
            log.warning(
                "%s position is outside the universe: Kelly does not manage it",
                p.symbol,
            )
    # Weights the risk engine counts: Kelly's positions, and the others as fixed.
    held = weights(positions, equity)
    current = {s: w for s, w in held.items() if s in UNIVERSE}
    fixed = {s: w for s, w in held.items() if s not in UNIVERSE}
    positions = [p for p in positions if p.symbol in UNIVERSE]
    shown = shown_symbols(signals, positions)
    flats = [
        no_edge(str(symbol), p_up)
        for symbol, p_up in signals["p_up"].items()
        if symbol not in shown
    ]
    if not shown:
        return None, Targets(targets=flats), []

    def review(targets: list[TargetPosition]) -> list[Verdict]:
        return review_book(
            targets,
            current=current,
            market_open=context.market_open,
            p_up={str(s): float(p) for s, p in signals["p_up"].items()},
            expired=context.expired,
            # The live price: the stop is placed from where the trade can be made (D-033).
            entries={str(s): float(p) for s, p in signals["price"].items()},
            forecasts=context.forecasts,
            fixed=fixed,
        )

    theses = latest_theses(context.engine)
    prompt = build_prompt(signals.loc[shown], positions, theses, equity, now)
    submissions = decide(client, prompt, context, shown, review, messages)
    # One target per symbol of the universe, in its order, so the journal reads the same.
    last = submissions[-1].targets
    book = sorted(last + flats, key=lambda t: UNIVERSE.index(t.symbol))
    return prompt, Targets(targets=book), submissions


if __name__ == "__main__":
    from kelly.data.market_data import make_data_client
    from kelly.execution.broker import (
        get_account,
        get_positions,
        make_client,
        market_is_open,
    )
    from kelly.forecast.pipeline import forecast_universe
    from kelly.forecast.timestral import load_forecaster
    from kelly.journal.queries import make_engine
    from kelly.risk.deadlines import expired_symbols
    from kelly.settings import get_settings

    settings = get_settings()
    trading = make_client(settings)
    now = datetime.now(NEW_YORK)
    signals, forecasts = forecast_universe(
        trading, make_data_client(settings), load_forecaster(), now.date()
    )
    positions = get_positions(trading)
    engine = make_engine(settings.database_url)
    prompt, targets, submissions = decide_book(
        make_mistral(settings),
        signals,
        positions,
        get_account(trading).equity,
        now,
        ToolContext(
            forecasts,
            engine,
            market_is_open(trading),
            expired_symbols(latest_theses(engine), now, [p.symbol for p in positions]),
        ),
    )
    print(prompt or "No symbol to show: the LLM was not called.")
    print(targets.model_dump_json(indent=2))
    for i, submission in enumerate(submissions, 1):
        print(f"--- Verdict on submission {i}")
        print(verdict_text(submission.targets, submission.verdicts))
