import json
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from kelly.api.app import api_token, app, bar_closes, journal
from kelly.evaluation.backtest import SCORE_COLUMNS, frozen
from kelly.evaluation.report import frozen_backtest, remembered, stops_hit
from kelly.forecast.pipeline import HORIZON
from kelly.journal.models import Cycle, Decision, Fill, TradeOrder
from kelly.journal.queries import make_engine, save_cycle

T1 = "2026-12-09T15:00:00+00:00"


def traded(hour: int, equity: float, spy: float, exposure: float) -> Cycle:
    """A traded cycle with a forecast kept for SPY, a conversation, and a long SPY of
    `exposure` held (the book the cycle found, no order sent)."""
    long = Decision(
        symbol="SPY",
        direction="long",
        size=exposure,
        confidence=0.6,
        rationale="p_up 0.6100 on price 700.00; skew 0.0123.",
        thesis="Up.",
        invalidation=Decimal(690),
        target=Decimal(710),
        horizon_hours=7,
        approved_direction="long",
        approved_size=exposure,
    )
    quantiles = {"q05": 697, "q10": 698, "q25": 699, "q50": 700, "q75": 701}
    return Cycle(
        started_at=datetime(2026, 12, 9, hour, 20, tzinfo=UTC),
        status="done",
        inputs={
            "equity": equity,
            "positions": [
                {
                    "symbol": "SPY",
                    "qty": exposure * equity / spy,
                    "market_value": exposure * equity,
                }
            ],
            "signals": {"SPY": {"p_up": 0.6, "price": spy}},
            "forecasts": {
                "SPY": {
                    "closes": [["2026-12-09T14:00:00+00:00", 700.0]],
                    "forecast": [{"time": T1, "q90": 702, "q95": 703} | quantiles],
                }
            },
        },
        prompt="SPY: p_up 0.6100, price 700.00",
        llm_output={"transcript": [{"role": "tool", "content": "ok"}]},
        decisions=[long],
    )


def fake_closes(symbols: tuple[str, ...], bar_starts: pd.DatetimeIndex) -> pd.Series:
    # SPY's 15:00 bar closed at 700.5: inside every range, above the live price 700.
    return pd.Series(
        [700.5], index=pd.MultiIndex.from_tuples([("SPY", pd.Timestamp(T1))])
    )


@pytest.fixture
def api(tmp_path: Path) -> Iterator[TestClient]:
    # A file, not "sqlite://": the API reads the journal from another thread.
    engine: Engine = make_engine(f"sqlite:///{tmp_path / 'journal.db'}")
    save_cycle(engine, traded(14, 100_000, 700, 0.5))
    save_cycle(engine, traded(16, 101_000, 707, 0.0))
    app.dependency_overrides.update(
        {
            journal: lambda: engine,
            bar_closes: lambda: fake_closes,
            api_token: lambda: None,
        }
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_evaluation_gathers_the_three_checks(api: TestClient) -> None:
    body = api.get("/evaluation").json()

    calibration = body["calibration"]
    assert (calibration["cycles"], calibration["points"], calibration["scored"]) == (
        2,
        2,
        2,
    )
    [step] = calibration["by_step"]
    assert (step["step"], step["count"], step["in50"]) == (1, 2, 1.0)
    assert calibration["p_up"] == []  # no point 7 hours ahead

    rationale = body["rationale"]
    assert (rationale["cycles"], rationale["checked"]) == (2, 6)
    assert {u["number"] for u in rationale["unsupported"]} == {"0.0123"}

    exposure = body["exposure_adjusted"]
    [segment] = exposure["segments"]
    assert segment["exposure"] == 0.5
    assert exposure["kelly"] == pytest.approx(0.01)
    assert exposure["benchmark"] == pytest.approx(0.005)  # half of SPY's +1%
    assert exposure["spy"] == pytest.approx(0.01)
    assert body["stops_hit"] == {"stops": 0, "openings": 0}  # SPY held, not opened


def test_evaluation_of_an_empty_journal(tmp_path: Path) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    app.dependency_overrides.update(
        {
            journal: lambda: engine,
            bar_closes: lambda: fake_closes,
            api_token: lambda: None,
        }
    )
    try:
        body = TestClient(app).get("/evaluation").json()
    finally:
        app.dependency_overrides.clear()

    assert body["calibration"] == {
        "cycles": 0,
        "points": 0,
        "scored": 0,
        "by_step": [],
        "p_up": [],
    }
    assert body["rationale"] == {"cycles": 0, "checked": 0, "unsupported": []}
    assert body["exposure_adjusted"]["segments"] == []
    assert body["stops_hit"] == {"stops": 0, "openings": 0}


def filled(client_id: str, symbol: str, side: str, qty: int) -> TradeOrder:
    """An order of `qty` shares, filled in full at $100 (none filled if qty is 0)."""
    at = datetime(2026, 12, 9, 15, tzinfo=UTC)
    return TradeOrder(
        client_order_id=client_id,
        symbol=symbol,
        side=side,
        qty=qty or 10,
        status="filled" if qty else "canceled",
        fills=[Fill(filled_at=at, qty=qty, price=Decimal(100))] if qty else [],
    )


def test_stops_hit_against_the_positions_opened() -> None:
    # Flat at first: a long SPY and a short XLE open. Next cycle: SPY flips to a short
    # (an opening), XLE's stop already filled, and a QQQ buy fills nothing.
    first = Cycle(
        started_at=datetime(2026, 12, 9, 14, 20, tzinfo=UTC),
        status="done",
        inputs={"positions": []},
        orders=[
            filled("kelly-1-SPY-0-buy-10", "SPY", "buy", 10),
            filled("kelly-1-XLE-0-sell-5", "XLE", "sell", 5),
        ],
    )
    stop = filled("stop-abc", "XLE", "buy", 5)
    second = Cycle(
        started_at=datetime(2026, 12, 9, 16, 20, tzinfo=UTC),
        status="done",
        inputs={
            "positions": [{"symbol": "SPY", "qty": 10, "market_value": 1_000}],
        },
        orders=[
            stop,
            filled("kelly-2-SPY-0-sell-20", "SPY", "sell", 20),
            filled("kelly-2-QQQ-0-buy-10", "QQQ", "buy", 0),
        ],
    )

    assert stops_hit([first, second], [stop]).model_dump() == {
        "stops": 1,
        "openings": 3,
    }


def test_frozen_backtest_round_trip(tmp_path: Path) -> None:
    scores = dict.fromkeys(SCORE_COLUMNS, 0.5)
    records = pd.DataFrame(
        [
            {"origin": origin, "symbol": symbol, "step": step, "p_up": 0.6}
            | scores
            | {"went_up": 1.0}
            for origin in ("2026-12-01T15:00", "2026-12-01T17:00")
            for symbol in ("SPY", "XLE")
            for step in range(1, HORIZON + 1)
        ]
    )
    path = tmp_path / "backtest_results.json"
    assert frozen_backtest(path) is None  # never frozen: the page says so

    path.write_text(json.dumps(frozen(records, date(2026, 12, 10))))
    backtest = frozen_backtest(path)

    assert backtest is not None
    assert (backtest.computed_on, backtest.origins, backtest.forecasts) == (
        date(2026, 12, 10),
        2,
        4,
    )
    assert [s.step for s in backtest.by_step] == list(range(1, HORIZON + 1))
    assert [s.symbol for s in backtest.by_symbol] == ["SPY", "XLE"]
    assert backtest.by_step[0].crps_timestral == 5000  # in basis points
    assert [(b.band, b.count) for b in backtest.p_up] == [("long (p_up >= 0.55)", 4)]


def test_a_cycle_shows_the_closes_of_its_forecast_hours(api: TestClient) -> None:
    body = api.get("/cycles/1").json()

    assert body["actuals"] == {"SPY": [["2026-12-09T15:00:00Z", 700.5]]}


def test_a_cycle_without_its_closes_is_still_shown(api: TestClient) -> None:
    def failing(*_: object) -> pd.Series:
        raise ConnectionError("Alpaca down")

    app.dependency_overrides[bar_closes] = lambda: failing

    body = api.get("/cycles/1").json()

    assert body["actuals"] == {}
    assert body["cycle"]["id"] == 1


def test_remembered_asks_only_for_closes_not_given_yet() -> None:
    asked: list[tuple[tuple[str, ...], list[pd.Timestamp]]] = []
    t1, t2 = pd.Timestamp(T1), pd.Timestamp("2026-12-09T16:00:00+00:00")

    def fetch(symbols: tuple[str, ...], bar_starts: pd.DatetimeIndex) -> pd.Series:
        asked.append((symbols, list(bar_starts)))
        # The 16:00 bar has not closed yet: no close for it.
        keys = [(s, t) for s in symbols for t in bar_starts if t == t1]
        if not keys:
            return pd.Series(dtype=float)
        return pd.Series([700.5] * len(keys), index=pd.MultiIndex.from_tuples(keys))

    closes = remembered(fetch)
    first = closes(("SPY",), pd.DatetimeIndex([t1, t2]))
    second = closes(("SPY",), pd.DatetimeIndex([t1, t2]))

    assert first[("SPY", t1)] == second[("SPY", t1)] == 700.5
    # The second visit asks only for the bar still open.
    assert asked == [(("SPY",), [t1, t2]), (("SPY",), [t2])]
    assert closes(("SPY",), pd.DatetimeIndex([t2])).empty
