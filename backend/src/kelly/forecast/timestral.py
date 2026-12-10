"""Probabilistic price forecasts from Timestral, Mistral's time-series foundation model."""

from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

if TYPE_CHECKING:  # the API imports this module and must not load torch
    from timestral import TimestralForecaster

MODEL_ID = "mistralai/Timestral-209M"


def load_forecaster(model_id: str = MODEL_ID) -> "TimestralForecaster":
    """Load Timestral on CPU. The weights are downloaded once to the Hugging Face cache."""
    from timestral import TimestralForecaster

    return TimestralForecaster.from_pretrained(model_id)


def forecast_prices(
    forecaster: "TimestralForecaster",
    closes: np.ndarray,
    horizon: int,
    past: pd.DataFrame | None = None,
    known: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Quantiles of the next `horizon` hourly closes: rows are steps ahead, columns the
    levels. The target is the price, not returns: quantiles read as price ranges.

    `past` covariates cover the context; `known` ones also the horizon. All go as
    numbers: Timestral encodes a categorical by its mean price, which is nearly the same
    for every hour, so the intraday pattern would be lost.
    """
    covariates = {}
    if past is not None:
        if len(past) != len(closes):
            raise ValueError(f"{len(past)} past covariates for {len(closes)} closes")
        covariates["past_covariates"] = as_rows(past)
    if known is not None:
        if len(known) != len(closes) + horizon:
            raise ValueError(
                f"{len(known)} known covariates for {len(closes)} closes"
                f" and {horizon} steps ahead"
            )
        covariates["known_covariates"] = as_rows(known)
    # Copy: pandas arrays are read-only, and Timestral's tensor shares their memory.
    forecast = forecaster.forecast(
        np.array(closes), prediction_length=horizon, **covariates
    )
    return pd.DataFrame(
        forecast.quantiles[0, 0].numpy(),
        index=pd.RangeIndex(1, horizon + 1, name="step"),
        columns=list(forecast.quantile_levels),
    )


def as_rows(df: pd.DataFrame) -> np.ndarray:
    """Timestral's covariate shape: (series, covariates, time), for one series."""
    return np.array(df, dtype=np.float32).T[np.newaxis]
