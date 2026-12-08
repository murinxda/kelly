"""Forecast and signals for the whole universe: calendar, bars, FRED, Timestral."""

import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.trading.client import TradingClient
from timestral import TimestralForecaster

from kelly.forecast import forecast_prices
from kelly.fred import FRED_SERIES, align_to_bars, get_fred_series
from kelly.known_future import holiday_flags, known_covariates, session_bar_starts
from kelly.market_data import UNIVERSE, Quote, get_hourly_bars, get_latest_quotes
from kelly.signals import compute_signals

HORIZON = 7  # hourly bars ahead: about one session
HISTORY_DAYS = 180  # context Timestral reads: about 900 hourly bars

log = logging.getLogger(__name__)


def forecast_universe(
    trading: TradingClient,
    data: StockHistoricalDataClient,
    forecaster: TimestralForecaster,
    today: date,
) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    """The signals table (one row per symbol: last bar, last close, live price, signals at
    the horizon) and each symbol's full forecast (one row per hour ahead, one column per
    quantile).

    The forecast reads the closed hourly bars; the signals are measured from the live
    price, not the last close, which is about 20 minutes old when a cycle runs (D-033).
    """
    start = today - timedelta(days=HISTORY_DAYS)
    # The calendar runs past today so the next HORIZON session bars are known.
    calendar_end = today + timedelta(days=10)
    bar_starts = session_bar_starts(trading, start, calendar_end)
    early_closes, before_holidays = holiday_flags(trading, start, calendar_end)
    bars = get_hourly_bars(data, UNIVERSE, bar_starts[bar_starts.date <= today])
    # FRED from a month earlier, so the first bars already have a value to carry.
    fred = get_fred_series(FRED_SERIES, start - timedelta(days=30))
    quotes = get_latest_quotes(data, UNIVERSE)

    # One Timestral call per symbol: simple, and fast enough for 9 symbols (~1.2 s).
    # Known improvement for a larger universe: batch all symbols in one call, shape
    # (series, variates, time), padding shorter histories with NaN (missing for Timestral)
    # and stacking the covariates the same way. Measured on a laptop CPU: 100 symbols take
    # 12.6 s one by one vs 1.9 s batched. Memory does not grow with the number of symbols:
    # it is the model's weights (~1.4 GB peak in total).
    rows = []
    forecasts = {}
    for symbol in UNIVERSE:
        symbol_bars = bars.loc[symbol]
        context = pd.DatetimeIndex(symbol_bars.index)
        future = bar_starts[bar_starts > context[-1]][:HORIZON]
        context_and_future = pd.DatetimeIndex(context.append(future))
        closes = symbol_bars["close"].to_numpy()
        forecast = forecast_prices(
            forecaster,
            closes,
            HORIZON,
            past=align_to_bars(fred, context),
            known=known_covariates(context_and_future, early_closes, before_holidays),
        )
        forecasts[symbol] = forecast
        price = live_price(quotes.get(symbol), closes[-1])
        signals = compute_signals(forecast, price)
        rows.append(
            {
                "symbol": symbol,
                "last_bar": context[-1],
                "last_close": closes[-1],
                "price": price,
            }
            | signals.model_dump()
        )
    return pd.DataFrame(rows).set_index("symbol"), forecasts


def live_price(quote: Quote | None, last_close: float) -> float:
    """The mid of the live IEX quote, or the last close when IEX shows no bid or no ask
    (a single exchange can have nothing on one side). Execution skips an opening with no
    usable quote anyway (D-032)."""
    if quote is None or quote.bid <= 0 or quote.ask <= 0:
        log.warning("no usable live quote: %s; using the last close", quote)
        return last_close
    return (quote.bid + quote.ask) / 2


if __name__ == "__main__":
    from kelly.broker import make_client
    from kelly.forecast import load_forecaster
    from kelly.market_data import make_data_client
    from kelly.settings import Settings

    settings = Settings()
    table, _ = forecast_universe(
        make_client(settings),
        make_data_client(settings),
        load_forecaster(),
        # The market's date, not the machine's: from Paris after 18:00 it is already
        # tomorrow locally, but still today in New York.
        datetime.now(ZoneInfo("America/New_York")).date(),
    )
    print(table.to_string(float_format="{:.4f}".format))
