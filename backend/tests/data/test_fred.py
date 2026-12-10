import io
from datetime import date
from typing import Any

import pandas as pd
import pytest

from kelly.data import fred

CSV = {
    "VIXCLS": "observation_date,VIXCLS\n2026-11-25,28.29\n2026-11-26,26.80\n",
    "DGS10": "observation_date,DGS10\n2026-11-25,4.85\n2026-11-26,\n",
}


def test_get_fred_series(monkeypatch: pytest.MonkeyPatch) -> None:
    urls: list[str] = []
    read_csv = pd.read_csv

    def fake_read_csv(url: str, **kwargs: Any) -> pd.DataFrame:
        urls.append(url)
        series_id = url.split("id=")[1].split("&")[0]
        return read_csv(io.StringIO(CSV[series_id]), **kwargs)

    monkeypatch.setattr(fred.pd, "read_csv", fake_read_csv)

    series = fred.get_fred_series(("VIXCLS", "DGS10"), start=date(2026, 11, 25))

    assert list(series.columns) == ["VIXCLS", "DGS10"]
    assert series.loc["2026-11-25", "DGS10"] == 4.85
    assert pd.isna(series.loc["2026-11-26", "DGS10"])  # holiday: empty cell
    assert all("cosd=2026-11-25" in url for url in urls)


def test_align_to_bars_never_uses_same_day_value() -> None:
    series = pd.DataFrame(
        {"VIXCLS": [20.0, 21.0, None, 23.0]},
        index=pd.to_datetime(["2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08"]),
    )
    # 14:00 UTC = 9:00 New York, first bar of the day.
    bar_starts = pd.DatetimeIndex(
        [
            "2026-12-04 14:00",  # Friday: Thursday's value
            "2026-12-07 14:00",  # Monday: Friday's value, over the weekend
            "2026-12-08 14:00",  # Tuesday: Monday is missing, Friday's value carried
            "2026-12-09 14:00",  # Wednesday: Tuesday's value
        ],
        tz="UTC",
    )

    aligned = fred.align_to_bars(series, bar_starts)

    assert aligned["VIXCLS"].tolist() == [20.0, 21.0, 21.0, 23.0]
    assert aligned.index.equals(bar_starts)


def test_align_to_bars_lags_yields_two_business_days() -> None:
    # FRED posts yields a day later than VIX: Friday's yield is not there on Monday.
    series = pd.DataFrame(
        {"DGS10": [5.06, 5.07, 5.08, 5.09]},
        index=pd.to_datetime(["2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07"]),
    )
    bar_starts = pd.DatetimeIndex(
        [
            "2026-12-04 14:00",  # Friday: Wednesday's yield
            "2026-12-07 14:00",  # Monday: Thursday's yield
            "2026-12-08 14:00",  # Tuesday: Friday's yield
            "2026-12-09 14:00",  # Wednesday: Monday's yield
        ],
        tz="UTC",
    )

    aligned = fred.align_to_bars(series, bar_starts)

    assert aligned["DGS10"].tolist() == [5.06, 5.07, 5.08, 5.09]
