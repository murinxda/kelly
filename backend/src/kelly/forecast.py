"""Probabilistic price forecasts from Timestral, Mistral's time-series foundation model."""

import numpy as np
import pandas as pd
from timestral import TimestralForecaster

MODEL_ID = "mistralai/Timestral-209M"


def load_forecaster(model_id: str = MODEL_ID) -> TimestralForecaster:
    """Load Timestral on CPU. The weights are downloaded once to the Hugging Face cache."""
    return TimestralForecaster.from_pretrained(model_id)


def forecast_prices(
    forecaster: TimestralForecaster, closes: np.ndarray, horizon: int
) -> pd.DataFrame:
    """Quantiles of the next `horizon` hourly closes of one symbol.

    Rows are steps ahead (1 = next bar), columns are quantile levels (0.01 to 0.99). The
    target is the price itself, not returns: quantiles read directly as price ranges, and
    a price is never negative, which matches Timestral's default clipping at 0.
    """
    # Copy: pandas hands out read-only arrays, and Timestral turns its input into a tensor
    # that shares memory with it.
    forecast = forecaster.forecast(np.array(closes), prediction_length=horizon)
    return pd.DataFrame(
        forecast.quantiles[0, 0].numpy(),
        index=pd.RangeIndex(1, horizon + 1, name="step"),
        columns=list(forecast.quantile_levels),
    )
