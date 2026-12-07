import io
from datetime import date
from typing import Any

import pandas as pd
import pytest

from kelly import fred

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
