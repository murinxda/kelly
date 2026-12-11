from datetime import date

import pandas as pd
import pytest

from kelly.experiments.earnings.ablation import (
    Interval,
    Report,
    bootstrap,
    paired,
    report,
    touches,
    verdict,
)

# Two origins at 15:00 New York (20:00 UTC in November), two stocks, 7 steps.
ORIGINS = pd.DatetimeIndex(["2026-11-16 20:00", "2026-11-17 20:00"], tz="UTC")


def test_touches_when_the_bars_ahead_reach_a_reaction_session() -> None:
    # From 15:00 on Tuesday 17: that bar, then Wednesday 18 from 9:00 to 14:00.
    future = pd.DatetimeIndex(
        ["2026-11-17 20:00", *pd.date_range("2026-11-18 14:00", periods=6, freq="h")],
        tz="UTC",
    )

    assert touches({date(2026, 11, 18)}, future)  # NVIDIA, after the close on the 17th
    assert touches({date(2026, 11, 17)}, future)  # the origin's own session
    assert not touches({date(2026, 11, 19)}, future)


def run(crps: float, in80: float = 0.8, only: str | None = None) -> pd.DataFrame:
    rows = [
        {
            "origin": origin,
            "symbol": symbol,
            "step": step,
            "crps_timestral": crps,
            "in80_timestral": in80,
        }
        for origin in ORIGINS
        for symbol in ("NVDA", "JPM")
        if only is None or symbol == only
        for step in range(1, 8)
    ]
    return pd.DataFrame(rows)


def test_paired_leaves_the_placebo_missing_away_from_earnings() -> None:
    table = paired(
        {"base": run(0.002), "flag": run(0.002), "placebo": run(0.003, only="NVDA")}
    )

    assert len(table) == 2 * 2 * 7
    assert table.loc[table["symbol"] == "NVDA", "crps_placebo"].eq(0.003).all()
    assert table.loc[table["symbol"] == "JPM", "crps_placebo"].isna().all()


def test_bootstrap_draws_whole_days() -> None:
    values = pd.Series([1.0] * 30 + [-1.0] * 10)
    days = pd.Series(["day 1"] * 30 + ["day 2"] * 10)

    interval = bootstrap(values, days)

    assert interval.mean == pytest.approx(0.5)
    assert -1 <= interval.low < interval.mean < interval.high <= 1


def test_report_near_earnings_and_overall() -> None:
    table = paired(
        {
            "base": run(0.0020),
            "flag": run(0.0019, in80=0.9),
            "placebo": run(0.0020, only="NVDA"),
        }
    )
    near = table["symbol"] == "NVDA"

    result = report(table, near, releases=1)

    assert (result.forecasts, result.near_earnings, result.days) == (4, 2, 2)
    assert result.crps_bps["flag_near"] == pytest.approx(19.0)
    assert result.flag_minus_base_near.high == pytest.approx(-1.0)
    assert result.flag_minus_base_all.mean == pytest.approx(-1.0)
    assert result.placebo_minus_base_near.mean == pytest.approx(0.0)
    assert result.in80_near_earnings == pytest.approx(
        {"base": 0.8, "flag": 0.9, "placebo": 0.8}
    )


GAIN = Interval(mean=-3.0, low=-5.0, high=-1.0)
NOTHING = Interval(mean=0.0, low=-2.0, high=2.0)
HARM = Interval(mean=0.5, low=0.2, high=0.8)


def result(near: Interval, everywhere: Interval, placebo: Interval) -> Report:
    return Report(
        forecasts=1,
        days=1,
        near_earnings=1,
        releases=1,
        crps_bps={},
        in80_near_earnings={},
        flag_minus_base_near=near,
        flag_minus_base_all=everywhere,
        placebo_minus_base_near=placebo,
    )


def test_rule_keeps_a_flag_that_helps_where_the_placebo_does_not() -> None:
    assert verdict(result(GAIN, NOTHING, NOTHING))["keep_live"]


@pytest.mark.parametrize(
    ("near", "everywhere", "placebo", "failed"),
    [
        (NOTHING, NOTHING, NOTHING, "helps_near_earnings"),
        (GAIN, HARM, NOTHING, "no_harm_elsewhere"),
        (GAIN, NOTHING, GAIN, "placebo_does_not"),
    ],
)
def test_rule_removes_the_flag(
    near: Interval, everywhere: Interval, placebo: Interval, failed: str
) -> None:
    checks = verdict(result(near, everywhere, placebo))

    assert not checks[failed]
    assert not checks["keep_live"]
