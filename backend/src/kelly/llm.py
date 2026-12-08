"""Kelly's decision: Mistral Large 4 with tools, answering with `Targets`.

The prompt carries what Kelly needs every cycle, in two sections: its positions, each with
the thesis it gave, and the new opportunities; tools let it dig deeper (a symbol's full
forecast, its recent decisions). The
answer is read straight into `Targets`, so a malformed or inconsistent book raises instead
of being traded (D-014). Step 6 replaces this final answer with the `submit_targets` tool
(D-022).
"""

import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pandas as pd
from mistralai.client import Mistral
from mistralai.client.models import (
    AssistantMessage,
    Function,
    TextChunk,
    Tool,
    ToolMessage,
)
from mistralai.extra import response_format_from_pydantic_model
from sqlalchemy import Engine

from kelly.broker import Position
from kelly.decision import TargetPosition, Targets
from kelly.journal import Decision, latest_theses, recent_cycles
from kelly.market_data import UNIVERSE
from kelly.pipeline import HORIZON
from kelly.risk import MAX_GROSS, MAX_NET, MAX_POSITION, MIN_EDGE

log = logging.getLogger(__name__)

# A dated version, not "mistral-large-latest": the model must not change under Kelly
# during the week, or cycles could not be compared or replayed.
MODEL = "mistral-large-4-0"
# Low but not zero: decisions stay steady, and step 12 can still sample several answers
# to measure how consistent they are.
TEMPERATURE = 0.3
# Tool rounds before the final answer. Past this the cycle fails rather than loop on.
MAX_ROUNDS = 5
# The most cycles the recent-decisions tool returns: enough context, bounded cost.
MAX_RECENT_CYCLES = 5

SYSTEM_PROMPT = f"""\
You are Kelly, an autonomous trader running a long/short book on a paper account.

Each cycle you get, per symbol, signals from Timestral, a time-series forecasting model,
for the price {HORIZON} session hours ahead:
- median_return: median forecast price against the last close (0.004 = +0.4%).
- p_up: probability that the price ends above the last close.
- range_width: width of the 80% forecast range, relative to the last close. Wider means
  less certain.

Decide a target position for every symbol shown: long, short or flat, with a size as a
fraction of equity. Closing a position is a flat target. The symbols come in two sections:
- Your positions: each with the thesis, invalidation level and target you gave, and its
  deadline.
  Keep, reduce or close each one, judged on its thesis.
- New opportunities: symbols with an edge that you do not hold. Open only what the
  forecast supports.
- Open or add to a long only if p_up is at least {0.5 + MIN_EDGE:.2f}, a short only if
  p_up is at most {0.5 - MIN_EDGE:.2f}. In between, the forecast is close to a coin flip:
  open nothing. You are shown only the symbols outside that band, plus those you hold; the
  others are set flat for you. Size by conviction and by uncertainty: smaller when the
  range is wide.
- This band is about opening, not closing: a position you hold may be kept at the same or
  a smaller size while p_up is in the band, until its deadline, if its thesis still holds
  and its invalidation level has not been reached. Close it when the thesis no longer
  holds, not because p_up moved into the band.
- For each long or short, give a thesis, an invalidation level (the price that proves the
  thesis wrong; it becomes the stop), a target price and a horizon in session hours.
- A position's deadline is set when you open it, from its horizon: keeping it does not
  move it. Past the deadline, the code keeps the position only if p_up is outside the band
  on its side, and closes it otherwise; if kept, it gets a new deadline from the horizon
  you give.
- In the rationale, cite the numbers you used, exactly as given.
- To keep a position, ask for it again: restate its thesis and say what changed since.
- A risk engine enforces these limits after you: at most {MAX_POSITION} per symbol, gross
  exposure (sum of sizes) at most {MAX_GROSS}, net exposure (longs minus shorts) between
  -{MAX_NET} and {MAX_NET}.
  Propose sizes you would accept as final, within these limits.
"""


def build_prompt(
    signals: pd.DataFrame,
    positions: list[Position],
    theses: dict[str, Decision],
    equity: float,
    now: datetime,
) -> str:
    """The cycle's inputs as text, in two sections: the positions Kelly holds, each with
    its thesis (from latest_theses) and its signals, then the new opportunities."""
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


def table(signals: pd.DataFrame) -> str:
    return signals.to_string(float_format="{:.4f}".format) if len(signals) else "none"


def positions_text(
    positions: list[Position], theses: dict[str, Decision], equity: float
) -> str:
    """One line per position, with the thesis Kelly gave for it. The broker's positions are
    the truth; the journal says what Kelly wanted. A thesis whose position is gone (stop
    hit, order not filled) is not shown: the symbol is judged afresh on its signals."""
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
    """What the tools read: this cycle's forecasts, and the journal."""

    forecasts: dict[str, pd.DataFrame]
    engine: Engine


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


def run_tool(context: ToolContext, name: str, arguments: dict[str, Any] | str) -> str:
    """Run one tool call and return its result as text.

    A malformed call (unknown tool, missing or bad arguments) gets an error text back, so
    the model can correct it: a tool call sends no order, failing the cycle protects
    nothing. Errors inside the tools themselves (the journal, say) still raise.
    """
    try:
        args = json.loads(arguments) if isinstance(arguments, str) else arguments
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


def answer_text(content: Any) -> str:
    """The text of Mistral's answer. With tools, Large 4 sends a list of chunks: its
    reasoning (ThinkChunk), then the answer (TextChunk). Only the answer is kept."""
    if isinstance(content, str):
        return content
    text = "".join(c.text for c in content or [] if isinstance(c, TextChunk))
    if not text:
        raise ValueError(f"Mistral returned no text answer: {content}")
    return text


def decide(
    client: Mistral, prompt: str, context: ToolContext, symbols: list[str]
) -> Targets:
    """Let Mistral Large 4 call tools, then read its final answer into Targets.

    Raises if the answer is missing or invalid, or if it is still calling tools after
    MAX_ROUNDS rounds.
    """
    messages: list[Any] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]
    for _ in range(MAX_ROUNDS):
        response = client.chat.complete(
            model=MODEL,
            messages=messages,
            tools=TOOLS,
            # Strict structured output: the final answer must match the schema of Targets.
            response_format=response_format_from_pydantic_model(Targets),
            temperature=TEMPERATURE,
        )
        message = response.choices[0].message if response.choices else None
        if message is None:
            raise ValueError(f"Mistral returned no message: {response}")
        if not message.tool_calls:
            # The answer must cover exactly the symbols shown in the prompt.
            return Targets.model_validate_json(
                answer_text(message.content), context={"symbols": symbols}
            )
        # Keep Mistral's tool calls in the conversation, then answer each one.
        messages.append(
            AssistantMessage(content=message.content, tool_calls=message.tool_calls)
        )
        for call in message.tool_calls:
            result = run_tool(context, call.function.name, call.function.arguments)
            messages.append(
                ToolMessage(
                    tool_call_id=call.id, name=call.function.name, content=result
                )
            )
    raise RuntimeError(f"Mistral still calling tools after {MAX_ROUNDS} rounds")


def shown_symbols(signals: pd.DataFrame, positions: list[Position]) -> list[str]:
    """The symbols worth the LLM's attention: a forecast with an edge (D-023), or a
    position to keep or close. The rule is enforced here, not left to the prompt."""
    held = {p.symbol for p in positions}
    return [
        str(symbol)
        for symbol, p_up in signals["p_up"].items()
        if p_up >= 0.5 + MIN_EDGE or p_up <= 0.5 - MIN_EDGE or symbol in held
    ]


def no_edge(symbol: str, p_up: float) -> TargetPosition:
    """The flat target the code sets for a symbol not shown to the LLM."""
    return TargetPosition(
        symbol=symbol,
        direction="flat",
        size=0,
        confidence=0,
        rationale=f"Set by code: p_up {p_up:.4f} is between {0.5 - MIN_EDGE:.2f} and"
        f" {0.5 + MIN_EDGE:.2f}, no edge, and no position held (D-023).",
    )


def decide_book(
    client: Mistral,
    signals: pd.DataFrame,
    positions: list[Position],
    equity: float,
    now: datetime,
    context: ToolContext,
) -> tuple[str | None, Targets]:
    """The whole book: the LLM decides the symbols shown, the code sets the rest flat.

    Returns the prompt (for the journal) and the targets. With nothing to show, the LLM is
    not called and the prompt is None.
    """
    # A position outside the universe (opened by hand, say) has no forecast and no valid
    # target: shown to the LLM, its answer for it would fail every cycle. Left aside, loudly.
    for p in positions:
        if p.symbol not in UNIVERSE:
            log.warning(
                "%s position is outside the universe: Kelly does not manage it",
                p.symbol,
            )
    positions = [p for p in positions if p.symbol in UNIVERSE]
    shown = shown_symbols(signals, positions)
    flats = [
        no_edge(str(symbol), p_up)
        for symbol, p_up in signals["p_up"].items()
        if symbol not in shown
    ]
    if not shown:
        return None, Targets(targets=flats)
    theses = latest_theses(context.engine)
    prompt = build_prompt(signals.loc[shown], positions, theses, equity, now)
    answer = decide(client, prompt, context, shown)
    # Validated against the whole universe: one target per symbol, none missing. In the
    # universe's order, so the journal reads the same way every cycle.
    book = sorted(answer.targets + flats, key=lambda t: UNIVERSE.index(t.symbol))
    return prompt, Targets(targets=book)


if __name__ == "__main__":
    from zoneinfo import ZoneInfo

    from kelly.broker import get_account, get_positions, make_client
    from kelly.forecast import load_forecaster
    from kelly.journal import make_engine
    from kelly.market_data import make_data_client
    from kelly.pipeline import forecast_universe
    from kelly.settings import Settings

    settings = Settings()
    trading = make_client(settings)
    now = datetime.now(ZoneInfo("America/New_York"))
    signals, forecasts = forecast_universe(
        trading, make_data_client(settings), load_forecaster(), now.date()
    )
    positions = get_positions(trading)
    prompt, targets = decide_book(
        Mistral(api_key=settings.mistral_api_key.get_secret_value()),
        signals,
        positions,
        get_account(trading).equity,
        now,
        ToolContext(forecasts, make_engine(settings.database_url)),
    )
    print(prompt or "No symbol to show: the LLM was not called.")
    print(targets.model_dump_json(indent=2))
