import numpy as np
import pandas as pd
import pytest

from kelly.evaluation.metrics import calibration_table, mean_scores, quantile_crps

LEVELS = np.array([0.1, 0.5, 0.9])


def test_crps_of_quantiles() -> None:
    # Outcome at the median: only the 10% and 90% quantiles cost something,
    # 0.1 * 10 below and 0.1 * 10 above: mean pinball 2/3, CRPS twice that.
    prices = np.array([90.0, 100.0, 110.0])
    assert quantile_crps(prices, LEVELS, 100.0) == pytest.approx(4 / 3)
    # An outcome far outside the range costs more than one inside it.
    assert quantile_crps(prices, LEVELS, 130.0) > 4 / 3


def test_crps_of_a_point_forecast_is_the_absolute_error() -> None:
    prices = np.full(3, 100.0)
    assert quantile_crps(prices, LEVELS, 103.0) == pytest.approx(3.0)
    assert quantile_crps(prices, LEVELS, 97.0) == pytest.approx(3.0)


def test_calibration_table_uses_the_risk_engine_bands() -> None:
    records = pd.DataFrame(
        {"p_up": [0.40, 0.45, 0.50, 0.55, 0.70], "went_up": [0.0, 1.0, 1.0, 1.0, 1.0]}
    )

    table = calibration_table(records)

    assert table.loc["short (p_up <= 0.45)", "count"] == 2  # 0.45 counts as short
    assert table.loc["short (p_up <= 0.45)", "share_up"] == pytest.approx(0.5)
    assert table.loc["no edge", "count"] == 1
    assert table.loc["long (p_up >= 0.55)", "mean_p_up"] == pytest.approx(0.625)


def test_mean_scores_counts_and_averages_per_group() -> None:
    scores = pd.DataFrame({"step": [1, 1, 2], "in80": [1.0, 0.0, 1.0]})

    table = mean_scores(scores, "step", ["in80"])

    assert list(table.columns) == ["count", "in80"]
    assert list(table["count"]) == [2, 1]
    assert list(table["in80"]) == [0.5, 1.0]
