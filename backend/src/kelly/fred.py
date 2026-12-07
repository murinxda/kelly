"""Daily macro series from FRED, used as past covariates for Timestral."""

from datetime import date

import pandas as pd

# VIX close (market fear), 2-year and 10-year US Treasury yields.
FRED_SERIES = ("VIXCLS", "DGS2", "DGS10")

# Public CSV download: no API key needed.
CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}&cosd={start}"


def get_fred_series(series_ids: tuple[str, ...], start: date) -> pd.DataFrame:
    """One column per series, indexed by observation date. Empty days (holidays) are NaN.

    A value dated D is known only after D's close, and FRED often publishes it a day or
    two later: when aligning with hourly bars, never use it on day D itself.
    """
    columns = [
        pd.read_csv(
            CSV_URL.format(series_id=series_id, start=start.isoformat()),
            index_col="observation_date",
            parse_dates=True,
        )[series_id]
        for series_id in series_ids
    ]
    return pd.concat(columns, axis=1)


def align_to_bars(series: pd.DataFrame, bar_starts: pd.DatetimeIndex) -> pd.DataFrame:
    """For each hourly bar, the latest value dated strictly before the bar's day.

    VIX and Treasury yields are public at the close of their day, so a value dated D is
    used from the first bar of the next trading day: never on D itself (no look-ahead).
    Missing days (holidays, recent days FRED has not published yet) carry the last value.
    """
    # Relabel each value with the day after its date, then take the latest label <= bar day.
    known_from = series.ffill().shift(1, freq="D")
    bar_days = pd.DatetimeIndex(bar_starts.tz_convert("America/New_York").date)
    return known_from.reindex(bar_days, method="ffill").set_axis(bar_starts)
