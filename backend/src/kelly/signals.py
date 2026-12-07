"""Trading signals derived from a Timestral price forecast."""

import numpy as np
import pandas as pd
from pydantic import BaseModel


class Signals(BaseModel):
    """What one symbol's forecast says about the end of the horizon."""

    median_return: float  # median forecast price vs last close: -0.004 = -0.4%
    p_up: float  # probability the price ends above the last close, 0.01 to 0.99
    range_width: float  # 80% range (10% to 90% quantiles) relative to the last close


def compute_signals(forecast: pd.DataFrame, last_close: float) -> Signals:
    """Signals at the last step of a forecast from forecast_prices.

    The median is used rather than a mean: Timestral gives quantiles, not a mean. P(up)
    reads the forecast distribution at the last close: the quantile levels are the
    cumulative probabilities, interpolated in between, so it stays within 0.01 to 0.99.
    """
    at_horizon = forecast.iloc[-1]
    levels = np.array(at_horizon.index, dtype=float)
    prices = at_horizon.to_numpy(dtype=float)
    p_below = float(np.interp(last_close, prices, levels))
    return Signals(
        median_return=at_horizon[0.5] / last_close - 1,
        p_up=1 - p_below,
        range_width=(at_horizon[0.9] - at_horizon[0.1]) / last_close,
    )
