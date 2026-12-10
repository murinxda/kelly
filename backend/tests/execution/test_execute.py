from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

import pandas as pd
import pytest
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.trading.client import TradingClient

from kelly.data.market_data import Quote
from kelly.execution import execute
from kelly.execution.broker import Position
from kelly.execution.planning import PlannedOrder
from kelly.journal.models import TradeOrder
from kelly.risk.engine import Verdict
from kelly.risk.stops import RestingStop

EQUITY = 100_000.0
NOW = datetime(2026, 12, 8, 15, 21, tzinfo=UTC)
STOP = RestingStop(order_id="1", qty=80, side="sell", trail_percent=3.0)


def verdict(symbol: str, weight: float, trail: float | None = None) -> Verdict:
    direction = "long" if weight > 0 else "short" if weight < 0 else "flat"
    return Verdict(
        symbol=symbol,
        direction=direction,
        size=abs(weight),
        approved_size=abs(weight),
        trail_percent=trail,
    )


def held(symbol: str, shares: int) -> Position:
    return Position(
        symbol=symbol,
        qty=shares,
        side="long" if shares > 0 else "short",
        market_value=shares * 100.0,
    )


def quote(symbol: str, mid: float) -> Quote:
    return Quote(symbol=symbol, bid=mid - 0.05, ask=mid + 0.05, timestamp=NOW)


# Every price at 100 when decided, forecast range 4%: a move beyond 1% skips an opening.
SIGNALS = pd.DataFrame(
    {"price": [100.0, 100.0], "range_width": [0.04, 0.04]},
    index=pd.Index(["SPY", "NVDA"], name="symbol"),
)


def run(
    monkeypatch: pytest.MonkeyPatch,
    verdicts: list[Verdict],
    positions: list[Position],
    quotes: dict[str, Quote],
    dry_run: bool = False,
) -> tuple[list[TradeOrder], list[str], list[dict[str, Any]], MagicMock]:
    """Run execute with Alpaca's reads faked; return its result, each trade_symbol call
    and the quote reader."""
    calls: list[dict[str, Any]] = []

    def trade_symbol(
        client: TradingClient,
        cycle_id: int,
        symbol: str,
        orders: list[PlannedOrder],
        trades: list[TradeOrder],
        **kwargs: Any,
    ) -> None:
        calls.append(
            {"symbol": symbol, "orders": orders, "cycle_id": cycle_id} | kwargs
        )
        trades += [
            TradeOrder(
                client_order_id=f"{symbol}-{i}",
                symbol=symbol,
                side=o.side,
                qty=o.qty,
                status="filled",
            )
            for i, o in enumerate(orders)
        ]

    get_quotes = MagicMock(return_value=quotes)
    monkeypatch.setattr(execute, "get_borrowable", lambda client, symbols: {"SPY"})
    monkeypatch.setattr(execute, "get_latest_quotes", get_quotes)
    monkeypatch.setattr(execute, "get_resting_stops", lambda client: {"NVDA": STOP})
    monkeypatch.setattr(execute, "trade_symbol", trade_symbol)
    trades, notes = execute.execute(
        MagicMock(spec=TradingClient),
        MagicMock(spec=StockHistoricalDataClient),
        42,
        verdicts,
        SIGNALS,
        positions,
        EQUITY,
        dry_run=dry_run,
    )
    return trades, notes, calls, get_quotes


def test_symbol_with_a_reduction_trades_first(monkeypatch: pytest.MonkeyPatch) -> None:
    # SPY grows from 50 to 150 shares, NVDA closes its 80: NVDA goes first.
    trades, notes, calls, _ = run(
        monkeypatch,
        [verdict("SPY", 0.15, trail=2.5), verdict("NVDA", 0.0)],
        [held("SPY", 50), held("NVDA", 80)],
        {"SPY": quote("SPY", 100.2), "NVDA": quote("NVDA", 100.0)},
    )

    assert [c["symbol"] for c in calls] == ["NVDA", "SPY"]
    nvda, spy = calls
    assert nvda["orders"] == [
        PlannedOrder(symbol="NVDA", side="sell", qty=80, opens=False)
    ]
    assert (nvda["current"], nvda["stop"], nvda["trail_percent"]) == (80, STOP, None)
    assert spy["orders"] == [
        PlannedOrder(symbol="SPY", side="buy", qty=100, opens=True)
    ]
    assert (spy["current"], spy["stop"], spy["trail_percent"]) == (50, None, 2.5)
    assert (spy["cycle_id"], spy["quote"]) == (42, quote("SPY", 100.2))
    assert [t.client_order_id for t in trades] == ["NVDA-0", "SPY-0"]
    assert notes == []


def test_opening_skipped_when_the_price_moved(monkeypatch: pytest.MonkeyPatch) -> None:
    # SPY is at 102 live: +2%, beyond a quarter of its 4% range.
    trades, notes, calls, _ = run(
        monkeypatch,
        [verdict("SPY", 0.10, trail=2.5)],
        [],
        {"SPY": quote("SPY", 102.0)},
    )

    assert (trades, calls) == ([], [])
    [note] = notes
    assert note.startswith("SPY: price moved +2.00% since the decision")


def test_nothing_to_send_reads_no_quote(monkeypatch: pytest.MonkeyPatch) -> None:
    # NVDA is not easy to borrow: no short opened, so no order at all.
    trades, notes, calls, get_quotes = run(
        monkeypatch, [verdict("NVDA", -0.05, trail=3.0)], [], {}
    )

    assert (trades, calls) == ([], [])
    assert notes == ["NVDA: not easy to borrow, no short opened or grown"]
    get_quotes.assert_not_called()


def test_dry_run_notes_the_orders_and_sends_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trades, notes, calls, _ = run(
        monkeypatch,
        [verdict("SPY", 0.15, trail=2.5), verdict("NVDA", 0.0)],
        [held("SPY", 50), held("NVDA", 80)],
        {"SPY": quote("SPY", 100.2), "NVDA": quote("NVDA", 100.0)},
        dry_run=True,
    )

    assert (trades, calls) == ([], [])
    assert notes == [
        "NVDA: dry run, sell 80 not sent",
        "SPY: dry run, buy 100 not sent",
    ]
