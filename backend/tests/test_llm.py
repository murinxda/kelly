import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pandas as pd
import pytest
from mistralai.client import Mistral
from mistralai.client.models import (
    AssistantMessage,
    ChatCompletionChoice,
    ChatCompletionResponse,
    FunctionCall,
    TextChunk,
    ThinkChunk,
    ToolCall,
    UsageInfo,
)
from pydantic import ValidationError

from kelly.broker import Position
from kelly.journal import Cycle, Decision, make_engine, save_cycle
from kelly.llm import (
    MAX_ROUNDS,
    MODEL,
    SYSTEM_PROMPT,
    ToolContext,
    build_prompt,
    deadline_text,
    decide,
    decide_book,
    run_tool,
    shown_symbols,
)
from kelly.market_data import UNIVERSE


def flat(symbol: str) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "direction": "flat",
        "size": 0,
        "confidence": 0.5,
        "rationale": "p_up 0.51: no edge",
        "thesis": None,
        "invalidation": None,
        "target": None,
        "horizon_hours": None,
    }


LONG_SPY = flat("SPY") | {
    "direction": "long",
    "size": 0.08,
    "confidence": 0.6,
    "rationale": "p_up 0.58, median_return 0.0030",
    "thesis": "Forecast leans up into CPI.",
    "invalidation": 672.1,
    "target": 688.0,
    "horizon_hours": 7,
}


def answer(content: dict[str, Any]) -> AssistantMessage:
    return AssistantMessage(content=json.dumps(content))


def tool_call(name: str, arguments: dict[str, Any]) -> AssistantMessage:
    call = ToolCall(
        id=f"call-{name}",
        function=FunctionCall(name=name, arguments=json.dumps(arguments)),
    )
    return AssistantMessage(content="", tool_calls=[call])


def fake_client(
    monkeypatch: pytest.MonkeyPatch, *replies: AssistantMessage
) -> tuple[Mistral, list[dict[str, Any]]]:
    """A real client whose network call returns the scripted replies, one per call."""
    client = Mistral(api_key="test")
    calls: list[dict[str, Any]] = []
    queue = list(replies)

    def complete(**kwargs: Any) -> ChatCompletionResponse:
        calls.append(kwargs | {"messages": list(kwargs["messages"])})  # as sent then
        return ChatCompletionResponse(
            id="test",
            object="chat.completion",
            model=MODEL,
            created=0,
            usage=UsageInfo(),
            choices=[
                ChatCompletionChoice(
                    index=0, finish_reason="stop", message=queue.pop(0)
                )
            ],
        )

    monkeypatch.setattr(client.chat, "complete", complete)
    return client, calls


def book(*targets: dict[str, Any]) -> dict[str, Any]:
    given = {target["symbol"] for target in targets}
    return {"targets": [*targets, *(flat(s) for s in UNIVERSE if s not in given)]}


def context() -> ToolContext:
    forecast = pd.DataFrame(
        [[670.0 + step, 680.0 + step, 690.0 + step] for step in range(1, 8)],
        index=pd.RangeIndex(1, 8, name="step"),
        columns=[0.1, 0.5, 0.9],
    )
    return ToolContext({"SPY": forecast}, make_engine("sqlite://"))


def test_decide_reads_the_book(monkeypatch: pytest.MonkeyPatch) -> None:
    client, calls = fake_client(monkeypatch, answer(book(LONG_SPY)))

    targets = decide(client, "the prompt", context(), list(UNIVERSE))

    [spy] = [t for t in targets.targets if t.symbol == "SPY"]
    assert spy.direction == "long"
    assert spy.invalidation == Decimal("672.1")
    [call] = calls
    assert call["model"] == MODEL
    assert call["messages"][1] == {"role": "user", "content": "the prompt"}
    assert [tool.function.name for tool in call["tools"]] == [
        "get_forecast",
        "get_recent_decisions",
    ]
    # Structured output: the schema of Targets is sent, in strict mode.
    assert call["response_format"]["json_schema"]["name"] == "Targets"
    assert call["response_format"]["json_schema"]["strict"] is True


def test_tool_result_goes_back_to_mistral(monkeypatch: pytest.MonkeyPatch) -> None:
    client, calls = fake_client(
        monkeypatch,
        tool_call("get_forecast", {"symbol": "SPY"}),
        answer(book(LONG_SPY)),
    )

    decide(client, "the prompt", context(), list(UNIVERSE))

    first, second = calls
    assert len(first["messages"]) == 2
    tool_reply = second["messages"][-1]
    assert tool_reply.tool_call_id == "call-get_forecast"
    assert "+7h" in tool_reply.content and "687.00" in tool_reply.content


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("get_recent_decisions", "{}"),  # missing argument
        ("get_recent_decisions", '{"cycles": "a few"}'),  # not a number
        ("get_forecast", "not json"),
        ("get_news", "{}"),  # unknown tool
    ],
)
def test_malformed_tool_call_gets_an_error_back(name: str, arguments: str) -> None:
    # A tool call sends no order: the model gets a chance to correct it.
    assert run_tool(context(), name, arguments).startswith(f"Invalid call to {name}")


def test_malformed_tool_call_does_not_fail_the_cycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, calls = fake_client(
        monkeypatch,
        tool_call("get_recent_decisions", {}),
        answer(book(LONG_SPY)),
    )

    targets = decide(client, "the prompt", context(), list(UNIVERSE))

    assert targets.targets[0].direction == "long"
    assert "Invalid call" in calls[1]["messages"][-1].content


def test_reasoning_chunks_are_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    # With tools, Large 4 answers with its reasoning first, then the JSON.
    reply = AssistantMessage(
        content=[
            ThinkChunk(thinking=[TextChunk(text="SPY leans up.")]),
            TextChunk(text=json.dumps(book(LONG_SPY))),
        ]
    )
    client, _ = fake_client(monkeypatch, reply)

    targets = decide(client, "the prompt", context(), list(UNIVERSE))

    assert targets.targets[0].symbol == "SPY"


def test_too_many_tool_rounds_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = fake_client(
        monkeypatch, *[tool_call("get_forecast", {"symbol": "SPY"})] * MAX_ROUNDS
    )

    with pytest.raises(RuntimeError):
        decide(client, "the prompt", context(), list(UNIVERSE))


def test_invalid_book_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    # A long with its stop above its target: refused, not traded.
    client, _ = fake_client(
        monkeypatch, answer(book(LONG_SPY | {"invalidation": 690.0}))
    )

    with pytest.raises(ValidationError):
        decide(client, "the prompt", context(), list(UNIVERSE))


def test_prompt_has_positions_with_theses_then_new_opportunities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    positions = [
        Position(symbol="XLE", qty=-50, side="short", market_value=-4500.0),
        Position(symbol="AAPL", qty=10, side="long", market_value=3500.0),
    ]
    tools = context()
    xle = Decision(
        **(LONG_SPY | {"symbol": "XLE", "direction": "short", "thesis": "Oil down."}),
        expires_at=datetime(2026, 12, 9, 15, tzinfo=UTC),
    )
    save_cycle(
        tools.engine,
        Cycle(
            started_at=datetime(2026, 12, 8, 14, 20, tzinfo=UTC),
            status="done",
            decisions=[xle, Decision(**LONG_SPY)],
        ),
    )
    client, _ = fake_client(
        monkeypatch, answer({"targets": [flat("SPY"), flat("XLE"), flat("AAPL")]})
    )
    now = datetime(2026, 12, 8, 15, 20, tzinfo=UTC)

    prompt, _ = decide_book(
        client, signals(SPY=0.58, XLE=0.44), positions, 100_000.0, now, tools
    )

    assert prompt is not None
    mine, new = prompt.split("## New opportunities")
    # Each position comes with the thesis from the journal, read by the code.
    assert "XLE: short 50 shares, -0.0450 of equity. Thesis (short): Oil down." in mine
    assert "deadline 2026-12-09T15:00+00:00." in mine
    assert "AAPL: long 10 shares, +0.0350 of equity. No thesis" in mine
    # SPY's thesis has no position (e.g. the stop was hit): not shown, SPY is judged
    # afresh as a new opportunity.
    assert "SPY" not in mine
    # Held symbols are shown in the first section only, AAPL even without an edge.
    assert "SPY" in new and "XLE" not in new and "AAPL" not in new


def test_recent_decisions_before_any_cycle() -> None:
    assert run_tool(context(), "get_recent_decisions", {"cycles": 3}) == (
        "No completed cycle yet."
    )


def test_prompt_shows_positions_and_signals() -> None:
    signals = pd.DataFrame(
        {"last_close": [680.1], "median_return": [0.003], "p_up": [0.58]},
        index=pd.Index(["SPY"], name="symbol"),
    )
    positions = [Position(symbol="XLE", qty=-50, side="short", market_value=-4500.0)]

    prompt = build_prompt(
        signals, positions, {}, 100_000.0, datetime(2026, 12, 7, 15, 20, tzinfo=UTC)
    )

    assert "XLE: short 50 shares, -0.0450 of equity" in prompt
    assert "680.1000" in prompt and "0.5800" in prompt
    assert "Equity: 100000.00" in prompt


def test_prompt_states_the_edge_threshold() -> None:
    prompt = " ".join(SYSTEM_PROMPT.split())  # the prompt wraps its lines
    assert "long only if p_up is at least 0.55" in prompt
    assert "short only if p_up is at most 0.45" in prompt


def test_thesis_without_deadline_must_re_qualify() -> None:
    assert deadline_text(Decision(**LONG_SPY)) == "no deadline: it must re-qualify now."


def test_prompt_keeps_held_positions_in_the_band() -> None:
    # D-023: the band is about opening. Without this, a long opened at p_up 0.56 would be
    # closed at 0.54, paying the spread twice for noise.
    prompt = " ".join(SYSTEM_PROMPT.split())
    assert "This band is about opening, not closing" in prompt
    assert "not because p_up moved into the band" in prompt


def signals(**p_ups: float) -> pd.DataFrame:
    """Signals for the whole universe: p_up 0.5 unless given."""
    return pd.DataFrame(
        {
            "last_close": [100.0] * len(UNIVERSE),
            "median_return": [0.0] * len(UNIVERSE),
            "p_up": [p_ups.get(symbol, 0.5) for symbol in UNIVERSE],
            "range_width": [0.03] * len(UNIVERSE),
        },
        index=pd.Index(UNIVERSE, name="symbol"),
    )


def test_shown_symbols_have_an_edge_or_a_position() -> None:
    held = [Position(symbol="XLV", qty=10, side="long", market_value=1850.0)]
    table = signals(SPY=0.55, QQQ=0.45, XLK=0.5499, XLF=0.4501, NVDA=0.30)

    assert shown_symbols(table, held) == ["SPY", "QQQ", "XLV", "NVDA"]


def test_book_shows_the_llm_only_symbols_with_an_edge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _ = fake_client(monkeypatch, answer({"targets": [LONG_SPY]}))
    now = datetime(2026, 12, 8, 15, 20, tzinfo=UTC)

    prompt, targets = decide_book(
        client, signals(SPY=0.58), [], 100_000.0, now, context()
    )

    assert prompt is not None and "SPY" in prompt and "QQQ" not in prompt
    assert [t.symbol for t in targets.targets] == list(UNIVERSE)
    by_symbol = {t.symbol: t for t in targets.targets}
    assert by_symbol["SPY"].direction == "long"
    assert by_symbol["QQQ"].direction == "flat"
    assert by_symbol["QQQ"].rationale.startswith("Set by code: p_up 0.5000")


def test_book_without_edge_does_not_call_the_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, calls = fake_client(monkeypatch)  # no reply scripted: a call would fail
    now = datetime(2026, 12, 8, 15, 20, tzinfo=UTC)

    prompt, targets = decide_book(client, signals(), [], 100_000.0, now, context())

    assert prompt is None and calls == []
    assert {t.direction for t in targets.targets} == {"flat"}


def test_answer_must_cover_only_the_symbols_shown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The LLM answers for the whole universe while it was shown only SPY.
    client, _ = fake_client(monkeypatch, answer(book(LONG_SPY)))

    with pytest.raises(ValidationError):
        decide(client, "the prompt", context(), ["SPY"])


def test_position_outside_the_universe_is_left_aside(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # A position opened by hand on a symbol Kelly does not trade.
    positions = [Position(symbol="TSLA", qty=10, side="long", market_value=4000.0)]
    client, _ = fake_client(monkeypatch, answer({"targets": [LONG_SPY]}))
    now = datetime(2026, 12, 8, 15, 20, tzinfo=UTC)

    prompt, targets = decide_book(
        client, signals(SPY=0.58), positions, 100_000.0, now, context()
    )

    assert prompt is not None and "TSLA" not in prompt
    assert [t.symbol for t in targets.targets] == list(UNIVERSE)
    assert "TSLA position is outside the universe" in caplog.text
