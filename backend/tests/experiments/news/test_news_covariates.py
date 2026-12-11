from datetime import UTC, datetime

import numpy as np
import pandas as pd
import pytest

from kelly.experiments.news.covariates import DECAY, HALF_LIFE_BARS, news_covariates
from kelly.experiments.news.store import NewsScore

# Two sessions of 7 bars, 9:00 to 15:00 New York (14:00 to 20:00 UTC in December).
BARS = pd.DatetimeIndex(
    [
        *pd.date_range("2026-12-08 14:00", periods=7, freq="h", tz="UTC"),
        *pd.date_range("2026-12-09 14:00", periods=7, freq="h", tz="UTC"),
    ]
)


def score(published: str, sentiment: float, relevance: float = 1.0) -> NewsScore:
    return NewsScore(
        article_id=0,
        symbol="NVDA",
        prompt_version="v1",
        published=datetime.fromisoformat(published).replace(tzinfo=UTC),
        headline="",
        sentiment=sentiment,
        relevance=relevance,
        model="test",
    )


def added(values: np.ndarray) -> list[float]:
    """What each bar added, the fading of the earlier bars taken out."""
    return list(np.round(values - np.r_[0, values[:-1]] * DECAY, 6))


def new_sentiment(covariates: pd.DataFrame) -> list[float]:
    return added(covariates["news_sentiment"].to_numpy())


def new_articles(covariates: pd.DataFrame) -> list[float]:
    return added(np.expm1(covariates["news_attention"].to_numpy()))


def test_article_lands_on_the_first_bar_that_closes_after_it() -> None:
    covariates = news_covariates(
        [
            score("2026-12-08 14:30", 0.8),  # during the 9:00 bar: on it
            score("2026-12-08 16:00", 0.8),  # 11:00 sharp: missed the 10:00 bar
            score("2026-12-09 02:00", 0.8),  # the night: next session's first bar
        ],
        BARS,
    )

    assert [i for i, n in enumerate(new_articles(covariates)) if n] == [0, 2, 7]


def test_sentiment_against_the_earlier_mean_times_relevance() -> None:
    covariates = news_covariates(
        [
            score("2026-12-08 14:30", 0.8),  # no earlier article: counts as is
            score("2026-12-08 15:30", 0.8),  # same as usual: adds nothing
            score("2026-12-08 16:30", -0.4, relevance=0.5),  # 0.5 × (-0.4 - 0.8)
        ],
        BARS,
    )

    assert new_sentiment(covariates)[:3] == [0.8, 0.0, -0.6]


def test_earlier_articles_set_the_tone_but_are_not_counted() -> None:
    covariates = news_covariates(
        [score("2026-12-01 15:00", 0.5), score("2026-12-08 14:30", 0.5)], BARS
    )

    assert new_sentiment(covariates)[0] == 0.0  # as usual
    assert covariates["news_attention"].iloc[0] == pytest.approx(np.log1p(1))


def test_fades_by_half_every_session() -> None:
    covariates = news_covariates([score("2026-12-08 14:30", 0.8)], BARS)

    sentiment = covariates["news_sentiment"]
    assert sentiment.iloc[HALF_LIFE_BARS] == pytest.approx(0.4)
    attention = np.expm1(covariates["news_attention"])  # the faded count
    assert attention.iloc[HALF_LIFE_BARS] == pytest.approx(0.5)


def test_no_news_is_zero() -> None:
    covariates = news_covariates([], BARS)

    assert covariates.index.equals(BARS)
    assert (covariates.to_numpy() == 0).all()
