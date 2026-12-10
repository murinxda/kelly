import pandas as pd
import pytest

from kelly.forecast.signals import compute_signals


def make_forecast(last_step: list[float]) -> pd.DataFrame:
    # Two steps ahead, quantiles 0.01 / 0.1 / 0.5 / 0.9 / 0.99: only the last step counts.
    levels = [0.01, 0.1, 0.5, 0.9, 0.99]
    return pd.DataFrame([[0.0] * 5, last_step], index=[1, 2], columns=levels)


def test_signals_at_horizon() -> None:
    forecast = make_forecast([95.0, 99.0, 101.0, 103.0, 107.0])

    signals = compute_signals(forecast, price=100.0)

    assert signals.median_price == pytest.approx(101.0)  # read, not computed (D-054)
    assert signals.median_return == pytest.approx(0.01)
    # 100 sits halfway between the 10% (99) and 50% (101) quantiles: 30% below, 70% above.
    assert signals.p_up == pytest.approx(0.7)
    assert signals.range_width == pytest.approx(0.04)


def test_p_up_stays_within_forecast_levels() -> None:
    forecast = make_forecast([95.0, 99.0, 101.0, 103.0, 107.0])

    # Last close below every quantile: at least 99% chance to end above it, not 100%.
    assert compute_signals(forecast, price=90.0).p_up == pytest.approx(0.99)
    assert compute_signals(forecast, price=110.0).p_up == pytest.approx(0.01)
