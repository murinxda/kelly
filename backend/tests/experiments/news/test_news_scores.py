from datetime import UTC, datetime
from typing import Any

import pytest
from mistralai.client import Mistral
from mistralai.client.models import (
    AssistantMessage,
    ChatCompletionChoice,
    ChatCompletionResponse,
    UsageInfo,
)
from pydantic import ValidationError
from sqlalchemy import Engine

from kelly.experiments.news.fetch import Article
from kelly.experiments.news.scores import (
    MODEL,
    PROMPT_VERSION,
    score_article,
    score_new_articles,
)
from kelly.experiments.news.store import make_store, news_scores, save_scores

PUBLISHED = datetime(2026, 12, 9, 13, 1, tzinfo=UTC)


@pytest.fixture
def engine() -> Engine:
    """An empty journal in memory, with the news scores' table (not in the journal's)."""
    return make_store("sqlite://")


def article(id: int, symbol: str = "NVDA") -> Article:
    return Article(
        id=id,
        symbol=symbol,
        published=PUBLISHED,
        headline=f"headline {id}",
        summary=f"summary {id}",
    )


def fake_client(
    monkeypatch: pytest.MonkeyPatch, *replies: str
) -> tuple[Mistral, list[dict[str, Any]]]:
    """A real client whose network call returns the scripted JSON, one per call."""
    client = Mistral(api_key="test")
    calls: list[dict[str, Any]] = []
    queue = list(replies)

    def complete(**kwargs: Any) -> ChatCompletionResponse:
        calls.append(kwargs)
        message = AssistantMessage(content=queue.pop(0))
        return ChatCompletionResponse(
            id="test",
            object="chat.completion",
            model=MODEL,
            created=0,
            usage=UsageInfo(),
            choices=[
                ChatCompletionChoice(index=0, finish_reason="stop", message=message)
            ],
        )

    monkeypatch.setattr(client.chat, "complete", complete)
    return client, calls


def test_score_article(monkeypatch: pytest.MonkeyPatch) -> None:
    client, calls = fake_client(monkeypatch, '{"sentiment": -0.4, "relevance": 0.9}')

    score = score_article(client, article(7))

    assert (score.article_id, score.symbol, score.published) == (7, "NVDA", PUBLISHED)
    assert (score.sentiment, score.relevance) == (-0.4, 0.9)
    assert (score.model, score.prompt_version) == (MODEL, PROMPT_VERSION)
    [call] = calls
    assert call["model"] == MODEL
    assert call["temperature"] == 0
    assert call["response_format"]["json_schema"]["name"] == "Score"
    asked = call["messages"][1].content
    assert asked == "Ticker: NVDA\nHeadline: headline 7\nSummary: summary 7"
    # No date: what the model knows of the days after weighs less.
    assert "2026" not in asked


def test_score_out_of_range_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = fake_client(monkeypatch, '{"sentiment": 1.5, "relevance": 0.9}')

    with pytest.raises(ValidationError):
        score_article(client, article(7))


def test_scores_only_new_articles(
    monkeypatch: pytest.MonkeyPatch, engine: Engine
) -> None:
    client, calls = fake_client(
        monkeypatch,
        '{"sentiment": 0.1, "relevance": 1}',
        '{"sentiment": 0.5, "relevance": 1}',
        '{"sentiment": -0.5, "relevance": 0.2}',
    )
    save_scores(engine, [score_article(client, article(1))])

    # Article 1 for NVDA is scored already; for AAPL it is not.
    scores = score_new_articles(
        client, engine, [article(1), article(1, "AAPL"), article(2)]
    )

    assert [(s.article_id, s.symbol) for s in scores] == [(1, "AAPL"), (2, "NVDA")]
    assert len(calls) == 3  # the first score, then the two new ones
    saved = news_scores(
        engine, PROMPT_VERSION, PUBLISHED, datetime(2026, 12, 10, tzinfo=UTC)
    )
    assert len(saved) == 3
