import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx2 as httpx
import pandas as pd
import pytest
from mistralai.client import Mistral
from mistralai.client.models import (
    AssistantMessage,
    ChatCompletionChoice,
    ChatCompletionResponse,
    FunctionCall,
    ToolCall,
    UsageInfo,
    UserMessage,
)

from kelly.agent.decision import TargetPosition
from kelly.agent.llm import (
    MAX_ROUNDS,
    MAX_SUBMISSIONS,
    MODEL,
    RETRY,
    SYSTEM_PROMPT,
    TARGETS_SCHEMA,
    ToolContext,
    build_prompt,
    deadline_text,
    decide,
    decide_book,
    run_tool,
    shown_symbols,
    transcript,
)
from kelly.execution.broker import Position
from kelly.journal.models import Cycle, Decision
from kelly.journal.queries import make_engine, save_cycle
from kelly.risk.engine import Verdict
from kelly.settings import UNIVERSE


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
    return ToolContext({"SPY": forecast}, make_engine("sqlite://"), True, set())


def submission(content: dict[str, Any]) -> AssistantMessage:
    return tool_call("submit_targets", content)


def done() -> AssistantMessage:
    """An answer with no tool call: the agent accepts its last verdict."""
    return AssistantMessage(content="The verdict suits me.")


def accept(targets: list[TargetPosition]) -> list[Verdict]:
    """A risk engine that approves everything: these tests are about the loop."""
    return [
        Verdict(
            symbol=t.symbol, direction=t.direction, size=t.size, approved_size=t.size
        )
        for t in targets
    ]


def test_the_schema_describes_the_book_for_the_llm() -> None:
    # The models' docstrings reach Mistral: notes for developers stay in comments.
    assert (
        TARGETS_SCHEMA["description"]
        == "One target for each symbol shown in the prompt."
    )
    position = TARGETS_SCHEMA["$defs"]["TargetPosition"]["description"]
    assert position == "The position wanted on one symbol. A flat target closes it."


def test_decide_records_the_conversation(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = fake_client(
        monkeypatch,
        tool_call("get_forecast", {"symbol": "SPY"}),
        submission(book(LONG_SPY)),
        done(),
    )
    messages: list[Any] = []

    decide(client, "the prompt", context(), list(UNIVERSE), accept, messages)
    journal = transcript(messages)

    # After the system prompt and the prompt: each of the agent's turns, each tool's
    # answer, and the final answer that accepts the verdict.
    assert [m["role"] for m in journal] == [
        "assistant",
        "tool",
        "assistant",
        "tool",
        "assistant",
    ]
    assert journal[0]["tool_calls"][0]["function"]["name"] == "get_forecast"
    assert journal[1]["name"] == "get_forecast"
    assert "SPY, price quantiles per hour ahead" in journal[1]["content"]
    assert journal[3]["name"] == "submit_targets"  # the risk engine's verdict
    assert journal[4]["content"] == "The verdict suits me."
    json.dumps(journal)  # the journal stores it as JSON


def test_decide_returns_the_submission(monkeypatch: pytest.MonkeyPatch) -> None:
    client, calls = fake_client(monkeypatch, submission(book(LONG_SPY)), done())

    [submitted] = decide(client, "the prompt", context(), list(UNIVERSE), accept)

    [spy] = [t for t in submitted.targets if t.symbol == "SPY"]
    assert spy.direction == "long"
    assert spy.invalidation == Decimal("672.1")
    assert submitted.verdicts[0].approved_size == 0.08
    first, second = calls
    assert first["model"] == MODEL
    assert first["messages"][1] == {"role": "user", "content": "the prompt"}
    assert [tool.function.name for tool in first["tools"]] == [
        "get_forecast",
        "get_recent_decisions",
        "submit_targets",
    ]
    # The schema of Targets, in strict mode; no structured final answer any more.
    submit_tool = first["tools"][2].function
    assert submit_tool.strict is True
    assert "targets" in submit_tool.parameters["properties"]
    assert "response_format" not in first
    # The verdict goes back to Mistral, with what it may do next.
    verdict = second["messages"][-1].content
    assert "SPY: long 0.0800 accepted." in verdict
    assert f"submit again ({MAX_SUBMISSIONS - 1} left)" in verdict


def test_tool_result_goes_back_to_mistral(monkeypatch: pytest.MonkeyPatch) -> None:
    client, calls = fake_client(
        monkeypatch,
        tool_call("get_forecast", {"symbol": "SPY"}),
        submission(book(LONG_SPY)),
        done(),
    )

    decide(client, "the prompt", context(), list(UNIVERSE), accept)

    first, second, _ = calls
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
        submission(book(LONG_SPY)),
        done(),
    )

    [submitted] = decide(client, "the prompt", context(), list(UNIVERSE), accept)

    assert submitted.targets[0].direction == "long"
    assert "Invalid call" in calls[1]["messages"][-1].content


def test_too_many_tool_rounds_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = fake_client(
        monkeypatch, *[tool_call("get_forecast", {"symbol": "SPY"})] * MAX_ROUNDS
    )

    with pytest.raises(RuntimeError):
        decide(client, "the prompt", context(), list(UNIVERSE), accept)


def test_invalid_submission_is_sent_back_and_not_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A long with its stop above its target: refused, not traded.
    client, calls = fake_client(
        monkeypatch,
        submission(book(LONG_SPY | {"invalidation": 690.0})),
        submission(book(LONG_SPY)),
        done(),
    )

    submissions = decide(client, "the prompt", context(), list(UNIVERSE), accept)

    assert len(submissions) == 1
    assert calls[1]["messages"][-1].content.startswith("Invalid submission")


def test_submission_must_cover_only_the_symbols_shown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The LLM submits the whole universe while it was shown only SPY.
    client, calls = fake_client(
        monkeypatch,
        submission(book(LONG_SPY)),
        submission({"targets": [LONG_SPY]}),
        done(),
    )

    [submitted] = decide(client, "the prompt", context(), ["SPY"], accept)

    assert [t.symbol for t in submitted.targets] == ["SPY"]
    assert "Invalid submission" in calls[1]["messages"][-1].content


def test_revisions_stop_after_the_last_submission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Three submissions: the third verdict is final, Mistral is not called again.
    client, calls = fake_client(
        monkeypatch, *[submission(book(LONG_SPY))] * MAX_SUBMISSIONS
    )

    submissions = decide(client, "the prompt", context(), list(UNIVERSE), accept)

    assert len(submissions) == len(calls) == MAX_SUBMISSIONS


def test_extra_submission_in_the_last_round_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls_ = [
        ToolCall(
            id=f"call-{i}",
            function=FunctionCall(
                name="submit_targets", arguments=json.dumps(book(LONG_SPY))
            ),
        )
        for i in range(MAX_SUBMISSIONS + 1)
    ]
    client, _ = fake_client(
        monkeypatch, AssistantMessage(content="", tool_calls=calls_)
    )

    submissions = decide(client, "the prompt", context(), list(UNIVERSE), accept)

    assert len(submissions) == MAX_SUBMISSIONS


def test_answer_without_submission_gets_a_reminder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, calls = fake_client(monkeypatch, done(), submission(book(LONG_SPY)), done())

    [submitted] = decide(client, "the prompt", context(), list(UNIVERSE), accept)

    assert submitted.targets[0].symbol == "SPY"
    assert calls[1]["messages"][-1] == {
        "role": "user",
        "content": "End by calling submit_targets.",
    }


def test_no_submission_after_the_reminder_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _ = fake_client(monkeypatch, done(), done())

    with pytest.raises(ValueError, match="without submitting"):
        decide(client, "the prompt", context(), list(UNIVERSE), accept)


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
        monkeypatch,
        submission({"targets": [flat("SPY"), flat("XLE"), flat("AAPL")]}),
        done(),
    )
    now = datetime(2026, 12, 8, 15, 20, tzinfo=UTC)

    prompt, _, _ = decide_book(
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
        {
            "last_bar": [datetime(2026, 12, 7, 14, tzinfo=UTC)],
            "last_close": [679.9],
            "price": [680.1],
            "median_price": [682.14],
            "median_return": [0.003],
            "p_up": [0.58],
            "range_width": [0.04],
        },
        index=pd.Index(["SPY"], name="symbol"),
    )
    positions = [Position(symbol="XLE", qty=-50, side="short", market_value=-4500.0)]

    prompt = build_prompt(
        signals, positions, {}, 100_000.0, datetime(2026, 12, 7, 15, 20, tzinfo=UTC)
    )

    assert "XLE: short 50 shares, -0.0450 of equity" in prompt
    # D-064: one line per symbol, each value named, so no column can be misread.
    assert (
        "- SPY: price 680.1000, median_price 682.1400, median_return 0.0030,"
        " p_up 0.5800, range_width 0.0400"
    ) in prompt
    assert "last_close" not in prompt and "679.9" not in prompt
    assert "Equity: 100000.00" in prompt


def test_prompt_states_the_edge_threshold() -> None:
    prompt = " ".join(SYSTEM_PROMPT.split())  # the prompt wraps its lines
    assert "long only if p_up is at least 0.55" in prompt
    assert "short only if p_up is at most 0.45" in prompt


def test_thesis_without_deadline_must_re_qualify() -> None:
    assert deadline_text(Decision(**LONG_SPY)) == "no deadline: it must re-qualify now."


def test_prompt_measures_signals_from_the_live_price() -> None:
    prompt = " ".join(SYSTEM_PROMPT.split())
    assert "p_up: probability that the price ends above the live price" in prompt
    assert "last close" not in prompt and "last_close" not in prompt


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
            "price": [101.0] * len(UNIVERSE),  # the live price, which the code uses
            "median_price": [101.0] * len(UNIVERSE),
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
    client, _ = fake_client(monkeypatch, submission({"targets": [LONG_SPY]}), done())
    now = datetime(2026, 12, 8, 15, 20, tzinfo=UTC)

    prompt, targets, submissions = decide_book(
        client, signals(SPY=0.58), [], 100_000.0, now, context()
    )

    assert prompt is not None and "SPY" in prompt and "QQQ" not in prompt
    assert [t.symbol for t in targets.targets] == list(UNIVERSE)
    by_symbol = {t.symbol: t for t in targets.targets}
    assert by_symbol["SPY"].direction == "long"
    assert by_symbol["QQQ"].direction == "flat"
    assert by_symbol["QQQ"].rationale.startswith("Set by code: p_up 0.5000")
    # The real risk engine reviewed it, from the live price (101, not the last close):
    # the scripted invalidation (672.1) is above it, so there is no room for a stop.
    [verdict] = submissions[0].verdicts
    assert verdict.approved_size == 0
    assert verdict.notes[0].startswith("refused: stop 101.00")


def test_book_without_edge_does_not_call_the_llm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, calls = fake_client(monkeypatch)  # no reply scripted: a call would fail
    now = datetime(2026, 12, 8, 15, 20, tzinfo=UTC)

    prompt, targets, submissions = decide_book(
        client, signals(), [], 100_000.0, now, context()
    )

    assert prompt is None and calls == [] and submissions == []
    assert {t.direction for t in targets.targets} == {"flat"}


def test_position_outside_the_universe_is_left_aside(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # A position opened by hand on a symbol Kelly does not trade.
    positions = [Position(symbol="TSLA", qty=10, side="long", market_value=4000.0)]
    client, _ = fake_client(monkeypatch, submission({"targets": [LONG_SPY]}), done())
    now = datetime(2026, 12, 8, 15, 20, tzinfo=UTC)

    prompt, targets, _ = decide_book(
        client, signals(SPY=0.58), positions, 100_000.0, now, context()
    )

    assert prompt is not None and "TSLA" not in prompt
    assert [t.symbol for t in targets.targets] == list(UNIVERSE)
    assert "TSLA position is outside the universe" in caplog.text


def test_a_failed_mistral_call_is_tried_again(monkeypatch: pytest.MonkeyPatch) -> None:
    # Mistral answers 503 then 429, then the completion: with RETRY the call succeeds.
    # The SDK's waits are skipped.
    monkeypatch.setattr("mistralai.client.utils.retries.time.sleep", lambda _: None)
    completion = {
        "id": "x",
        "object": "chat.completion",
        "model": MODEL,
        "created": 0,
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "ok"},
                "finish_reason": "stop",
            }
        ],
    }
    answers = [
        httpx.Response(503),
        httpx.Response(429),
        httpx.Response(200, json=completion),
    ]
    seen = []

    def mistral_api(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answers.pop(0)

    client = Mistral(
        api_key="key",
        client=httpx.Client(transport=httpx.MockTransport(mistral_api)),
        retry_config=RETRY,
    )
    response = client.chat.complete(model=MODEL, messages=[UserMessage(content="hi")])

    message = response.choices[0].message
    assert message is not None
    assert message.content == "ok"
    assert len(seen) == 3
