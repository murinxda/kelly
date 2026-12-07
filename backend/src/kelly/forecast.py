"""Probabilistic price forecasts from Timestral, Mistral's time-series foundation model."""

import numpy as np
import pandas as pd
from timestral import TimestralForecaster

MODEL_ID = "mistralai/Timestral-209M"

# Known-future covariates passed as categories: 15:00 is not "more" than 10:00.
CATEGORICAL = ["hour", "weekday"]


def load_forecaster(model_id: str = MODEL_ID) -> TimestralForecaster:
    """Load Timestral on CPU. The weights are downloaded once to the Hugging Face cache."""
    return TimestralForecaster.from_pretrained(model_id)


def forecast_prices(
    forecaster: TimestralForecaster,
    closes: np.ndarray,
    horizon: int,
    past: pd.DataFrame | None = None,
    known: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Quantiles of the next `horizon` hourly closes of one symbol.

    Rows are steps ahead (1 = next bar), columns are quantile levels (0.01 to 0.99). The
    target is the price itself, not returns: quantiles read directly as price ranges, and
    a price is never negative, which matches Timestral's default clipping at 0.

    Optional covariates, one column each:
    - `past`: one row per context bar (e.g. aligned FRED series), known up to now only;
    - `known`: one row per context bar plus one per future bar (from known_covariates);
      CATEGORICAL columns are passed as categories, the others as numbers or 0/1 flags.
    """
    covariates = {}
    if past is not None:
        assert len(past) == len(closes)
        covariates["past_covariates"] = as_rows(past)
    if known is not None:
        assert len(known) == len(closes) + horizon
        covariates["known_covariates"] = as_rows(known.drop(columns=CATEGORICAL))
        covariates["categorical_known_covariates"] = as_rows(known[CATEGORICAL])
    # Copy: pandas hands out read-only arrays, and Timestral turns its input into a tensor
    # that shares memory with it.
    forecast = forecaster.forecast(
        np.array(closes), prediction_length=horizon, **covariates
    )
    return pd.DataFrame(
        forecast.quantiles[0, 0].numpy(),
        index=pd.RangeIndex(1, horizon + 1, name="step"),
        columns=list(forecast.quantile_levels),
    )


def as_rows(df: pd.DataFrame) -> np.ndarray:
    """Timestral's covariate shape: (series, covariates, time), here for one series.

    np.array copies: pandas hands out read-only arrays (see forecast_prices).
    """
    return np.array(df, dtype=np.float32).T[np.newaxis]
