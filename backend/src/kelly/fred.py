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
