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
    UsageInfo,
)
from pydantic import ValidationError

from kelly.broker import Position
from kelly.llm import MODEL, build_prompt, decide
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


def fake_client(
    monkeypatch: pytest.MonkeyPatch, answer: dict[str, Any]
) -> tuple[Mistral, list[dict[str, Any]]]:
    """A real client whose network call returns `answer` as Mistral's JSON content; the
    SDK's own parsing into Targets still runs."""
    client = Mistral(api_key="test")
    calls: list[dict[str, Any]] = []

    def complete(**kwargs: Any) -> ChatCompletionResponse:
        calls.append(kwargs)
        return ChatCompletionResponse(
            id="test",
            object="chat.completion",
            model=MODEL,
            created=0,
            usage=UsageInfo(),
            choices=[
                ChatCompletionChoice(
                    index=0,
                    finish_reason="stop",
                    message=AssistantMessage(content=json.dumps(answer)),
                )
            ],
        )

    monkeypatch.setattr(client.chat, "complete", complete)
    return client, calls


def book(*targets: dict[str, Any]) -> dict[str, Any]:
    given = {target["symbol"] for target in targets}
    return {"targets": [*targets, *(flat(s) for s in UNIVERSE if s not in given)]}


def test_decide_reads_the_book(monkeypatch: pytest.MonkeyPatch) -> None:
    client, calls = fake_client(monkeypatch, book(LONG_SPY))

    targets = decide(client, "the prompt")

    [spy] = [t for t in targets.targets if t.symbol == "SPY"]
    assert spy.direction == "long"
    assert spy.invalidation == Decimal("672.1")
    [call] = calls
    assert call["model"] == MODEL
    assert call["messages"][1] == {"role": "user", "content": "the prompt"}
    # Structured output: the schema of Targets is sent, in strict mode.
    assert call["response_format"]["json_schema"]["name"] == "Targets"
    assert call["response_format"]["json_schema"]["strict"] is True


def test_invalid_book_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    # A long with its stop above its target: refused, not traded.
    client, _ = fake_client(monkeypatch, book(LONG_SPY | {"invalidation": 690.0}))

    with pytest.raises(ValidationError):
        decide(client, "the prompt")


def test_prompt_shows_positions_and_signals() -> None:
    signals = pd.DataFrame(
        {"last_close": [680.1], "median_return": [0.003], "p_up": [0.58]},
        index=pd.Index(["SPY"], name="symbol"),
    )
    positions = [Position(symbol="XLE", qty=-50, side="short", market_value=-4500.0)]

    prompt = build_prompt(
        signals, positions, 100_000.0, datetime(2026, 12, 7, 15, 20, tzinfo=UTC)
    )

    assert "XLE: short -50 shares, -0.0450 of equity" in prompt
    assert "680.1000" in prompt and "0.5800" in prompt
    assert "Equity: 100000.00" in prompt
