"""Daily macro series from FRED, used as past covariates for Timestral."""

from datetime import date

import pandas as pd

from kelly.settings import NEW_YORK

# VIX close (market fear), 2-year and 10-year US Treasury yields.
FRED_SERIES = ("VIXCLS", "DGS2", "DGS10")

# Business days from a value's date to the first day Kelly may use it. FRED posts VIX the
# next morning, but Treasury yields only later: on a Monday afternoon, Friday's yields are
# still missing. Using the same lag in the history as live avoids look-ahead.
PUBLICATION_LAG = {"VIXCLS": 1, "DGS2": 2, "DGS10": 2}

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
    """For each hourly bar, the latest value Kelly could have known at the bar's start.

    A value dated D is used from PUBLICATION_LAG business days after D (VIX: the next
    day, yields: the day after), never earlier: the history Timestral reads and the live
    run see the same lag, so no look-ahead. Missing days (holidays, recent days FRED has
    not published yet) carry the last value. Business days ignore market holidays: right
    after one, a value can be used a day before FRED actually posts it.
    """
    bar_days = pd.DatetimeIndex(bar_starts.tz_convert(NEW_YORK).date)
    # Relabel each value with the first day it is known, then take the latest label <= bar
    # day.
    columns = [
        series[name]
        .ffill()
        .shift(PUBLICATION_LAG[name], freq="B")
        .reindex(bar_days, method="ffill")
        for name in series.columns
    ]
    return pd.concat(columns, axis=1).set_axis(bar_starts)
