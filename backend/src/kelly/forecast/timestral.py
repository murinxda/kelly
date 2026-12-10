"""Probabilistic price forecasts from Timestral, Mistral's time-series foundation model."""

from typing import TYPE_CHECKING

import numpy as np
import pandas as pd

if TYPE_CHECKING:  # loaded only when the model is (timestral.load_forecaster): the
    # API imports this module and must not load Timestral and torch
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
    """Quantiles of the next `horizon` hourly closes of one symbol.

    Rows are steps ahead (1 = next bar), columns are quantile levels (0.01 to 0.99). The
    target is the price itself, not returns: quantiles read directly as price ranges, and
    a price is never negative, which matches Timestral's default clipping at 0.

    Optional covariates, one column each:
    - `past`: one row per context bar (e.g. aligned FRED series), known up to now only;
    - `known`: one row per context bar plus one per future bar (from known_covariates).

    Every covariate is passed as a number, `hour` and `weekday` included. Timestral would
    replace a categorical covariate by the mean target per category over the context: with
    prices as the target, every hour gets nearly the same mean price (753.97 to 754.49 on
    SPY), so the intraday pattern would be lost. As numbers, they keep their shape.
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
