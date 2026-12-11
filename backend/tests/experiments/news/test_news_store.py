from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, inspect
from sqlalchemy.exc import IntegrityError

from kelly.experiments.news.store import (
    NewsScore,
    make_store,
    news_scores,
    save_scores,
    scored_articles,
)
from kelly.journal.queries import make_engine


@pytest.fixture
def engine() -> Engine:
    """An empty journal in memory, with the news scores' table (not in the journal's)."""
    return make_store("sqlite://")


def test_the_journal_alone_has_no_news_table() -> None:
    assert "news_score" not in inspect(make_engine("sqlite://")).get_table_names()
    assert "news_score" in inspect(make_store("sqlite://")).get_table_names()


def score(article_id: int, symbol: str, hour: int, version: str = "v1") -> NewsScore:
    return NewsScore(
        article_id=article_id,
        symbol=symbol,
        prompt_version=version,
        published=datetime(2026, 12, 9, hour, tzinfo=UTC),
        headline=f"headline {article_id}",
        sentiment=-0.5,
        relevance=0.9,
        model="mistral-small",
    )


def test_scored_articles_per_prompt_version(engine: Engine) -> None:
    save_scores(
        engine, [score(1, "NVDA", 13), score(1, "AAPL", 13), score(2, "NVDA", 9)]
    )
    save_scores(engine, [score(1, "NVDA", 13, version="v2")])

    assert scored_articles(engine, "v1") == {(1, "NVDA"), (1, "AAPL"), (2, "NVDA")}
    assert scored_articles(engine, "v2") == {(1, "NVDA")}
    assert scored_articles(engine, "v3") == set()


def test_news_scores_in_window_oldest_first(engine: Engine) -> None:
    save_scores(
        engine,
        [
            score(3, "NVDA", 15),
            score(1, "NVDA", 13),
            score(2, "AAPL", 13),
            score(4, "MSFT", 9),
        ],
    )
    save_scores(engine, [score(5, "NVDA", 14, version="v2")])

    scores = news_scores(
        engine,
        "v1",
        datetime(2026, 12, 9, 10, tzinfo=UTC),
        datetime(2026, 12, 9, 15, tzinfo=UTC),  # excluded: the 15:00 article is out
    )

    assert [(s.article_id, s.symbol) for s in scores] == [(2, "AAPL"), (1, "NVDA")]
    assert scores[0].published == datetime(2026, 12, 9, 13, tzinfo=UTC)
    assert (scores[0].sentiment, scores[0].relevance) == (-0.5, 0.9)


def test_an_article_is_scored_once_per_version(engine: Engine) -> None:
    save_scores(engine, [score(1, "NVDA", 13)])

    with pytest.raises(IntegrityError):
        save_scores(engine, [score(1, "NVDA", 13)])
