"""Do news make Timestral's forecasts better? The backtest run four times (D-059).

On the 6 stocks with news, same origins, context and covariates; only the news change:
- base: as live today, no news;
- news: plus the covariates of D-058, computed at each origin from its context only;
- placebo: the same news six weeks late, the same series at the wrong time;
- noise: the same news at random times, a diagnostic only, not in the rule: does any
  covariate of this shape help (then the gain is Timestral's), or only one that keeps how
  much each stock is in the news (the placebo does)?

Scores are paired by (origin, symbol, step), and the difference with the base gets a 95%
interval from a bootstrap by day. The rule to adopt news was set before the first run.

Run from `backend/`, with the news scored in the database at `DATABASE_URL`
(`python -m kelly.experiments.news.scores 270`):
`uv run python -m kelly.experiments.news.ablation [--csv PATH]` (about 40 minutes of
Timestral; `--csv` keeps the paired scores).
"""

import json
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
from pydantic import BaseModel

from kelly.data.market_data import make_data_client
from kelly.evaluation.backtest import run_backtest
from kelly.execution.broker import make_client
from kelly.experiments.news.covariates import news_covariates
from kelly.experiments.news.scores import PROMPT_VERSION
from kelly.experiments.news.store import NewsScore, make_store, news_scores
from kelly.forecast.pipeline import HORIZON
from kelly.settings import NEW_YORK, get_settings

NEWS_SYMBOLS = (
    "AAPL",
    "MSFT",
    "NVDA",
    "JPM",
    "LLY",
    "WMT",
)  # the ETFs get none (D-063)
VARIANTS = ("base", "news", "placebo", "noise")
PLACEBO_DELAY = timedelta(days=42)
DRAWS = 2000
# The rule (D-059): coverage of the 80% range may move by at most this much.
MAX_COVERAGE_CHANGE = 0.02


def scattered(scores: list[NewsScore], seed: int = 0) -> list[NewsScore]:
    """The noise's news: each article at a random time between the first and the last
    one, the same scores. What stays is the shape; what goes is when, and how much the
    stock is in the news at a time."""
    if not scores:
        return []
    first = min(s.published for s in scores)
    span = max(s.published for s in scores) - first
    draws = np.random.default_rng(seed).random(len(scores))
    return [
        s.model_copy(update={"published": first + span * float(u)})
        for s, u in zip(scores, draws, strict=True)
    ]


def delayed(scores: list[NewsScore], delay: timedelta) -> list[NewsScore]:
    """The placebo's news: each article dated `delay` after it came out."""
    return [s.model_copy(update={"published": s.published + delay}) for s in scores]


def news_past(
    scores: dict[str, list[NewsScore]], attention: dict[tuple[str, pd.Timestamp], float]
) -> Callable[[str, pd.DatetimeIndex], pd.DataFrame]:
    """`extra_past` for the backtest: the news covariates of the context, as live. Notes
    each context's last attention, for the busiest origins."""

    def extra_past(symbol: str, context: pd.DatetimeIndex) -> pd.DataFrame:
        covariates = news_covariates(scores[symbol], context)
        attention[(symbol, context[-1])] = covariates["news_attention"].iloc[-1]
        return covariates

    return extra_past


def paired(runs: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """One row per (origin, symbol, step): each variant's CRPS, coverage, MASE, p_up."""
    keys = ["origin", "symbol", "step"]
    columns = {
        "crps_timestral": "crps",
        "in80_timestral": "in80",
        "mase_timestral": "mase",
        "p_up": "p_up",
    }
    table = runs["base"][[*keys, "went_up"]]
    for name, run in runs.items():
        renamed = run[keys + list(columns)].rename(
            columns={old: f"{new}_{name}" for old, new in columns.items()}
        )
        table = table.merge(renamed, on=keys, validate="one_to_one")
    return table


def day_of(origins: pd.Series) -> pd.Series:
    return pd.to_datetime(origins, utc=True).dt.tz_convert(NEW_YORK).dt.date


class Interval(BaseModel):
    mean: float
    low: float  # 95% interval
    high: float


class VariantScores(BaseModel):
    crps_bps: float  # in basis points of the price
    in80: float  # share of outcomes inside the 80% range
    mase: float
    auc: float  # p_up against what happened, at the horizon


class Report(BaseModel):
    origins: int
    forecasts: int
    days: int
    variants: dict[str, VariantScores]
    news_minus_base_bps: Interval  # CRPS, paired: below 0 is better
    placebo_minus_base_bps: Interval
    noise_minus_base_bps: Interval | None = None  # diagnostic, not in the rule


def bootstrap(
    values: pd.Series, days: pd.Series, draws: int = DRAWS, seed: int = 0
) -> Interval:
    """The mean of `values` and its 95% interval, the days drawn with replacement (each
    with all its rows: an origin's symbols and steps move together)."""
    per_day = values.groupby(days).agg(["sum", "count"])
    picks = np.random.default_rng(seed).integers(0, len(per_day), (draws, len(per_day)))
    sums = per_day["sum"].to_numpy()[picks].sum(axis=1)
    counts = per_day["count"].to_numpy()[picks].sum(axis=1)
    low, high = np.quantile(sums / counts, [0.025, 0.975])
    return Interval(mean=float(values.mean()), low=float(low), high=float(high))


def auc(p_up: pd.Series, went_up: pd.Series) -> float:
    """How often an up outcome had a higher p_up than a down one (0.5: no direction)."""
    ranks = p_up.rank()
    ups = went_up == 1
    n_up, n_down = int(ups.sum()), int((~ups).sum())
    return float((ranks[ups].sum() - n_up * (n_up + 1) / 2) / (n_up * n_down))


def report(table: pd.DataFrame) -> Report:
    """Every number the rule and the report need, from the paired scores."""
    days = day_of(table["origin"])
    at_horizon = table[table["step"] == HORIZON]
    variants = {
        name: VariantScores(
            crps_bps=float(table[f"crps_{name}"].mean() * 10_000),
            in80=float(table[f"in80_{name}"].mean()),
            mase=float(table[f"mase_{name}"].mean()),
            auc=auc(at_horizon[f"p_up_{name}"], at_horizon["went_up"]),
        )
        for name in VARIANTS
        if f"crps_{name}" in table
    }
    return Report(
        origins=int(table["origin"].nunique()),
        forecasts=len(table) // HORIZON,
        days=int(days.nunique()),
        variants=variants,
        news_minus_base_bps=bootstrap(
            (table["crps_news"] - table["crps_base"]) * 10_000, days
        ),
        placebo_minus_base_bps=bootstrap(
            (table["crps_placebo"] - table["crps_base"]) * 10_000, days
        ),
        noise_minus_base_bps=bootstrap(
            (table["crps_noise"] - table["crps_base"]) * 10_000, days
        )
        if "crps_noise" in table
        else None,
    )


def verdict(report: Report) -> dict[str, bool]:
    """The rule of D-059, set before the first run."""
    placebo = report.placebo_minus_base_bps
    coverage_change = report.variants["news"].in80 - report.variants["base"].in80
    checks = {
        "crps_improves": report.news_minus_base_bps.high < 0,
        "ranges_stay_calibrated": abs(coverage_change) <= MAX_COVERAGE_CHANGE,
        "placebo_does_not": placebo.low <= 0 <= placebo.high,
    }
    return checks | {"adopt": all(checks.values())}


def busiest(table: pd.DataFrame, attention: pd.Series) -> pd.DataFrame:
    """The rows whose origin had the most news: top quarter of attention."""
    return table[attention >= attention.quantile(0.75)]


def run(today: date, scores: list[NewsScore]) -> tuple[pd.DataFrame, pd.Series]:
    """The three backtests, paired; and each row's attention at its origin."""
    from kelly.forecast.timestral import load_forecaster  # loads torch: only to run

    settings = get_settings()
    trading, data = make_client(settings), make_data_client(settings)
    forecaster = load_forecaster()
    by_symbol = {s: [x for x in scores if x.symbol == s] for s in NEWS_SYMBOLS}
    late = {s: delayed(x, PLACEBO_DELAY) for s, x in by_symbol.items()}
    attention: dict[tuple[str, pd.Timestamp], float] = {}
    extra = {
        "base": None,
        "news": news_past(by_symbol, attention),
        "placebo": news_past(late, {}),
        "noise": news_past({s: scattered(x) for s, x in by_symbol.items()}, {}),
    }
    runs = {}
    for name, extra_past in extra.items():
        print(f"{name}...", flush=True)
        runs[name] = run_backtest(
            trading, data, forecaster, today,
            symbols=NEWS_SYMBOLS, extra_past=extra_past,
        )  # fmt: skip
    table = paired(runs)
    # Every origin is after a session's first bar: its last context bar is an hour before.
    last_bar = pd.to_datetime(table["origin"], utc=True) - pd.Timedelta(hours=1)
    keys = zip(table["symbol"], last_bar, strict=True)
    return table, pd.Series([attention[k] for k in keys], index=table.index)


def main() -> None:
    engine = make_store(get_settings().database_url)
    scores = news_scores(
        engine, PROMPT_VERSION, datetime(2000, 1, 1, tzinfo=UTC), datetime.now(UTC)
    )
    table, attention = run(datetime.now(NEW_YORK).date(), scores)
    if "--csv" in sys.argv:
        table.assign(attention=attention).to_csv(sys.argv[sys.argv.index("--csv") + 1])
    result = report(table)
    print(result.model_dump_json(indent=1))
    print(
        "Busiest quarter:", report(busiest(table, attention)).model_dump_json(indent=1)
    )
    print("Rule (D-059):", json.dumps(verdict(result)))


if __name__ == "__main__":
    main()
