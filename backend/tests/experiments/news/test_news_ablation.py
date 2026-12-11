from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from kelly.experiments.news import ablation as news_ablation
from kelly.experiments.news.ablation import (
    Interval,
    Report,
    VariantScores,
    auc,
    bootstrap,
    delayed,
    news_past,
    paired,
    report,
    scattered,
    verdict,
)
from kelly.experiments.news.store import NewsScore

ORIGINS = pd.DatetimeIndex(
    ["2026-12-08 15:00", "2026-12-08 17:00", "2026-12-09 15:00", "2026-12-10 15:00"],
    tz="UTC",
)


def score(published: datetime) -> NewsScore:
    return NewsScore(
        article_id=1,
        symbol="NVDA",
        prompt_version="v1",
        published=published,
        headline="",
        sentiment=0.5,
        relevance=1.0,
        model="test",
    )


def test_placebo_news_come_late() -> None:
    came_out = datetime(2026, 12, 8, 15, tzinfo=UTC)

    [late] = delayed([score(came_out)], timedelta(days=42))

    assert late.published == came_out + timedelta(days=42)
    assert late.sentiment == 0.5


def test_noise_news_at_random_times_with_the_same_scores() -> None:
    first = datetime(2026, 6, 1, tzinfo=UTC)
    last = datetime(2026, 12, 1, tzinfo=UTC)
    scores = [
        score(first),
        *(score(first + timedelta(hours=h)) for h in range(9)),
        score(last),
    ]

    noise = scattered(scores)

    assert [s.sentiment for s in noise] == [s.sentiment for s in scores]
    assert all(first <= s.published <= last for s in noise)
    # Ten articles in the first ten hours are now spread over six months.
    assert sum(s.published < first + timedelta(days=1) for s in noise) < 5
    assert scattered(scores) == noise  # a fixed seed: the run can be repeated
    assert scattered([]) == []


def test_news_past_is_computed_on_the_context_and_notes_attention() -> None:
    context = pd.date_range("2026-12-08 14:00", periods=3, freq="h", tz="UTC")
    attention: dict[tuple[str, pd.Timestamp], float] = {}
    extra_past = news_past(
        {"NVDA": [score(datetime(2026, 12, 8, 14, 30, tzinfo=UTC))]}, attention
    )

    covariates = extra_past("NVDA", context)

    assert covariates.index.equals(context)
    assert list(covariates.columns) == ["news_sentiment", "news_attention"]
    assert attention[("NVDA", context[-1])] == covariates["news_attention"].iloc[-1]


def run(crps: float, in80: float) -> pd.DataFrame:
    """A backtest's records: 2 symbols at each origin, 7 steps."""
    rows = [
        {
            "origin": origin,
            "symbol": symbol,
            "step": step,
            "crps_timestral": crps,
            "in80_timestral": in80,
            "mase_timestral": 1.0,
            "p_up": 0.4 + 0.1 * (symbol == "NVDA"),
            "went_up": float(symbol == "NVDA"),
        }
        for origin in ORIGINS
        for symbol in ("NVDA", "JPM")
        for step in range(1, 8)
    ]
    return pd.DataFrame(rows)


def test_paired_has_each_variant_side_by_side() -> None:
    table = paired({"base": run(0.002, 0.8), "news": run(0.001, 0.8)})

    assert len(table) == len(ORIGINS) * 2 * 7
    assert (table["crps_base"] == 0.002).all()
    assert (table["crps_news"] == 0.001).all()
    assert {"in80_news", "mase_news", "p_up_news", "went_up"} <= set(table.columns)


def test_bootstrap_draws_whole_days() -> None:
    # Day 1 is +1 on 30 rows, day 2 is -1 on 10 rows: whatever is drawn, a mean between
    # -1 and 1, and exactly the row mean when both days come once.
    values = pd.Series([1.0] * 30 + [-1.0] * 10)
    days = pd.Series(["day 1"] * 30 + ["day 2"] * 10)

    interval = bootstrap(values, days)

    assert interval.mean == pytest.approx(0.5)
    assert -1 <= interval.low < interval.mean < interval.high <= 1


def test_auc() -> None:
    went_up = pd.Series([0.0, 0.0, 1.0, 1.0])
    assert auc(pd.Series([0.1, 0.2, 0.8, 0.9]), went_up) == 1.0
    assert auc(pd.Series([0.9, 0.8, 0.2, 0.1]), went_up) == 0.0
    assert auc(pd.Series([0.5, 0.5, 0.5, 0.5]), went_up) == 0.5


def test_report_pairs_the_variants() -> None:
    table = paired(
        {
            "base": run(0.0020, 0.80),
            "news": run(0.0019, 0.81),
            "placebo": run(0.0020, 0.80),
            "noise": run(0.0021, 0.80),
        }
    )

    result = report(table)

    assert (result.origins, result.forecasts, result.days) == (4, 8, 3)
    assert result.variants["news"].crps_bps == pytest.approx(19.0)
    assert result.news_minus_base_bps.high == pytest.approx(-1.0)
    assert result.noise_minus_base_bps is not None
    assert result.noise_minus_base_bps.mean == pytest.approx(1.0)
    assert result.variants["base"].auc == 1.0  # p_up was higher for NVDA, which rose


def result(news: Interval, placebo: Interval, news_in80: float = 0.80) -> Report:
    scores = VariantScores(crps_bps=20.0, in80=0.80, mase=2.5, auc=0.5)
    return Report(
        origins=1,
        forecasts=1,
        days=1,
        variants={
            "base": scores,
            "news": scores.model_copy(update={"in80": news_in80}),
            "placebo": scores,
        },
        news_minus_base_bps=news,
        placebo_minus_base_bps=placebo,
    )


GAIN = Interval(mean=-0.3, low=-0.5, high=-0.1)
NOTHING = Interval(mean=0.0, low=-0.2, high=0.2)


def test_rule_adopts_a_gain_the_placebo_does_not_have() -> None:
    assert verdict(result(GAIN, NOTHING))["adopt"]


@pytest.mark.parametrize(
    ("news", "placebo", "news_in80", "failed"),
    [
        (NOTHING, NOTHING, 0.80, "crps_improves"),  # within the noise
        (GAIN, NOTHING, 0.83, "ranges_stay_calibrated"),  # coverage moved by 0.03
        (GAIN, GAIN, 0.80, "placebo_does_not"),  # late news help as much
    ],
)
def test_rule_refuses(
    news: Interval, placebo: Interval, news_in80: float, failed: str
) -> None:
    checks = verdict(result(news, placebo, news_in80))

    assert not checks[failed]
    assert not checks["adopt"]


def test_symbols_with_news_are_in_the_universe() -> None:
    from kelly.settings import UNIVERSE

    assert set(news_ablation.NEWS_SYMBOLS) <= set(UNIVERSE)
