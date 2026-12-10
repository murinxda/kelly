"""Scores shared by the backtest (D-028) and the live calibration (D-051): CRPS of a
forecast given as quantiles, p_up against what happened in the risk engine's bands, and
the mean of each score per group."""

import numpy as np
import pandas as pd

from kelly.risk.engine import MIN_EDGE


def quantile_crps(prices: np.ndarray, levels: np.ndarray, actual: float) -> float:
    """CRPS of a forecast given as quantiles: twice the mean pinball loss over the levels.

    The pinball loss of the q-level quantile punishes an outcome above it by q per unit of
    error and below it by 1 - q. Averaged over many levels it approximates the CRPS, which
    for a point forecast (all quantiles equal) is the absolute error. Lower is better, in
    price units.
    """
    error = actual - prices
    pinball = np.maximum(levels * error, (levels - 1) * error)
    return float(2 * pinball.mean())


def calibration_table(records: pd.DataFrame) -> pd.DataFrame:
    """Is p_up calibrated, in the bands the risk engine uses (D-023)? Per band: how many
    forecasts, their mean p_up, and the share that actually ended above the last close."""
    band = np.select(
        [records["p_up"] <= 0.5 - MIN_EDGE, records["p_up"] >= 0.5 + MIN_EDGE],
        [
            f"short (p_up <= {0.5 - MIN_EDGE:.2f})",
            f"long (p_up >= {0.5 + MIN_EDGE:.2f})",
        ],
        default="no edge",
    )
    return records.groupby(band).agg(
        count=("p_up", "size"), mean_p_up=("p_up", "mean"), share_up=("went_up", "mean")
    )


def mean_scores(scores: pd.DataFrame, by: str, columns: list[str]) -> pd.DataFrame:
    """How many rows and the mean of each of `columns`, per `by` (step or symbol)."""
    table = scores.groupby(by)[columns].mean()
    table.insert(0, "count", scores.groupby(by).size())
    return table
