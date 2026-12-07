from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import torch

from kelly.forecast import forecast_prices


def test_forecast_prices_returns_quantiles_per_step() -> None:
    levels = (0.1, 0.5, 0.9)
    # Shape (series, variates, horizon, quantiles), as Timestral returns it.
    quantiles = torch.tensor([[[[99.0, 100.0, 101.0], [98.0, 100.5, 103.0]]]])
    forecaster = MagicMock()
    forecaster.forecast.return_value = SimpleNamespace(
        quantiles=quantiles, quantile_levels=levels
    )
    closes = np.array([100.0, 100.2, 99.9])

    forecast = forecast_prices(forecaster, closes, horizon=2)

    assert list(forecast.columns) == [0.1, 0.5, 0.9]
    assert forecast.index.tolist() == [1, 2]
    assert forecast[0.9].tolist() == [101.0, 103.0]
    (context,), kwargs = forecaster.forecast.call_args
    np.testing.assert_array_equal(context, closes)
    assert context is not closes  # a copy, never the caller's array
    assert kwargs == {"prediction_length": 2}
