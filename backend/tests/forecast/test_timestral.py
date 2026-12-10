from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pandas as pd
import pytest
import torch

from kelly.forecast.timestral import forecast_prices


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


def test_forecast_prices_passes_covariates_in_timestral_shapes() -> None:
    forecaster = MagicMock()
    forecaster.forecast.return_value = SimpleNamespace(
        quantiles=torch.zeros(1, 1, 2, 1), quantile_levels=(0.5,)
    )
    closes = np.array([100.0, 101.0, 102.0])
    past = pd.DataFrame({"VIXCLS": [20.0, 21.0, 22.0], "DGS10": [4.0, 4.1, 4.2]})
    known = pd.DataFrame(  # 3 context bars + 2 future bars
        {
            "hour": [13, 14, 15, 9, 10],
            "weekday": [1, 1, 1, 2, 2],
            "fomc_day": [0, 0, 0, 1, 1],
        }
    )

    forecast_prices(forecaster, closes, horizon=2, past=past, known=known)

    kwargs = forecaster.forecast.call_args.kwargs
    assert kwargs["past_covariates"].shape == (1, 2, 3)
    # All numeric, hour and weekday included: no categorical covariates.
    assert kwargs["known_covariates"].shape == (1, 3, 5)
    assert kwargs["known_covariates"][0, 0].tolist() == [13, 14, 15, 9, 10]
    assert kwargs["known_covariates"][0, 2].tolist() == [0, 0, 0, 1, 1]
    assert "categorical_known_covariates" not in kwargs


def test_forecast_prices_rejects_known_covariates_without_horizon() -> None:
    known = pd.DataFrame({"hour": [13, 14, 15], "weekday": [1, 1, 1]})

    with pytest.raises(ValueError, match="3 known covariates for 3 closes"):
        forecast_prices(MagicMock(), np.array([1.0, 2.0, 3.0]), horizon=2, known=known)
