import logging
import signal
import time
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pandas as pd
import pytest
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.trading.client import TradingClient
from sqlalchemy import Engine

from kelly import cycle
from kelly.agent.decision import TargetPosition, Targets
from kelly.agent.llm import Submission, no_edge
from kelly.execution.broker import Account
from kelly.journal.models import Cycle, Decision, Fill, TradeOrder
from kelly.journal.queries import latest_theses, load_cycle, make_engine
from kelly.risk.engine import Verdict
from kelly.settings import UNIVERSE

EQUITY = 100_000.0
NOW = datetime(2026, 12, 8, 15, 21, tzinfo=UTC)


# Every price at 100 when decided, forecast range 4%: a move beyond 1% skips an opening.
SIGNALS = pd.DataFrame(
    {"price": [100.0, 100.0], "range_width": [0.04, 0.04]},
    index=pd.Index(["SPY", "NVDA"], name="symbol"),
)


SPY_LONG = TargetPosition(
    symbol="SPY",
    direction="long",
    size=0.10,
    confidence=0.6,
    rationale="p_up 0.62 on the live price.",
    thesis="Momentum into the close.",
    invalidation=Decimal(98),
    target=Decimal(105),
    horizon_hours=3,
)
FLATS = [no_edge(s, 0.5) for s in UNIVERSE if s != "SPY"]
SPY_VERDICT = Verdict(
    symbol="SPY",
    direction="long",
    size=0.10,
    approved_size=0.08,
    notes=["cut to 0.08 by the net limit"],
    trail_percent=2.0,
)
# Session hours from 16:00 UTC: a 3-hour horizon from NOW ends at 18:00.
SESSION = pd.date_range("2026-12-08 16:00", periods=20, freq="h", tz="UTC")


def stop_fill(alpaca_id: str = "abc") -> TradeOrder:
    """SPY's trailing stop as filled_stops gives it: it sold 10 shares at $99."""
    return TradeOrder(
        client_order_id=f"stop-{alpaca_id}",
        symbol="SPY",
        side="sell",
        qty=10,
        alpaca_id=alpaca_id,
        status="filled",
        fills=[
            Fill(
                filled_at=datetime(2026, 12, 8, 15, 10, tzinfo=UTC),
                qty=10,
                price=Decimal("99.00"),
            )
        ],
    )


def cycle_run(
    monkeypatch: pytest.MonkeyPatch,
    *,
    market_open: bool = True,
    shown: bool = True,
    dry_run: bool = False,
    engine: Engine | None = None,
    stops: tuple[str, ...] = (),
    **overrides: Any,
) -> tuple[Engine, int, list[dict[str, Any]]]:
    """Run run_cycle with every step faked; return the journal, the cycle id and each
    execute call, with the journal as it stood when execute was called. `stops` are the
    Alpaca ids of the stop fills Alpaca reports (none by default)."""
    engine = engine or make_engine("sqlite://")
    signals = SIGNALS.assign(p_up=[0.62, 0.5], last_bar=pd.Timestamp(NOW))
    submissions = [Submission(targets=[SPY_LONG], verdicts=[SPY_VERDICT])]
    book = Targets(
        targets=[SPY_LONG, *FLATS] if shown else [no_edge("SPY", 0.5), *FLATS]
    )
    calls: list[dict[str, Any]] = []

    def execute(
        *args: Any, dry_run: bool, trades: list[TradeOrder]
    ) -> tuple[list[TradeOrder], list[str]]:
        _, _, cycle_id, verdicts, *_ = args
        calls.append(
            {
                "cycle_id": cycle_id,
                "verdicts": verdicts,
                "dry_run": dry_run,
                "journal": load_cycle(engine, cycle_id),
            }
        )
        sent = TradeOrder(
            client_order_id=f"kelly-{cycle_id}-SPY-0-buy-80",
            symbol="SPY",
            side="buy",
            qty=80,
            limit_price=Decimal("100.30"),
            status="filled",
            fills=[],
        )
        trades.append(sent)
        return trades, ["SPY: price moved +0.40% since the decision"]

    account = Account(
        equity=EQUITY, cash=EQUITY, buying_power=EQUITY, shorting_enabled=True
    )
    fakes = {
        "forecast_universe": lambda *args: (signals, {}),
        "get_account": lambda client: account,
        "get_positions": lambda client: [],
        "filled_stops": lambda client, symbols: [stop_fill(s) for s in stops],
        "market_is_open": lambda client: market_open,
        "decide_book": lambda *args: (
            ("the prompt", book, submissions) if shown else (None, book, [])
        ),
        "session_bar_starts": lambda client, start, end: SESSION,
        "execute": execute,
    }
    for name, fake in (fakes | overrides).items():
        monkeypatch.setattr(cycle, name, fake)
    cycle_id = cycle.run_cycle(
        MagicMock(spec=TradingClient),
        MagicMock(spec=StockHistoricalDataClient),
        MagicMock(),
        MagicMock(),
        engine,
        NOW,
        dry_run=dry_run,
    )
    return engine, cycle_id, calls


def test_cycle_records_the_decision_before_its_orders(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, cycle_id, [call] = cycle_run(monkeypatch)

    # When the orders went out, the cycle was running with its decisions saved.
    assert call["journal"].status == "running"
    assert len(call["journal"].decisions) == len(UNIVERSE)
    assert (call["cycle_id"], call["verdicts"]) == (cycle_id, [SPY_VERDICT])
    saved = load_cycle(engine, cycle_id)
    assert saved.status == "done" and saved.finished_at is not None
    assert saved.prompt == "the prompt"
    assert saved.inputs["signals"]["SPY"]["p_up"] == 0.62
    assert saved.llm_output is not None
    [submission] = saved.llm_output["submissions"]
    assert submission["verdicts"][0]["approved_size"] == 0.08
    spy = next(d for d in saved.decisions if d.symbol == "SPY")
    assert (spy.size, spy.approved_size, spy.approved_direction) == (0.10, 0.08, "long")
    assert spy.risk_note == (
        "cut to 0.08 by the net limit; SPY: price moved +0.40% since the decision"
    )
    assert spy.expires_at == datetime(2026, 12, 8, 18, tzinfo=UTC)
    [order] = saved.orders
    assert order.client_order_id == f"kelly-{cycle_id}-SPY-0-buy-80"


def test_market_closed_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    engine, cycle_id, calls = cycle_run(monkeypatch, market_open=False)

    assert calls == []
    saved = load_cycle(engine, cycle_id)
    assert (saved.status, saved.orders) == ("done", [])
    spy = next(d for d in saved.decisions if d.symbol == "SPY")
    assert spy.risk_note == "cut to 0.08 by the net limit"


def test_nothing_to_show_records_the_flats(monkeypatch: pytest.MonkeyPatch) -> None:
    # No edge and no position: the LLM is not called, the code sets every symbol flat.
    engine, cycle_id, calls = cycle_run(monkeypatch, shown=False)

    assert calls == []
    saved = load_cycle(engine, cycle_id)
    assert saved.prompt is None and saved.llm_output == {"submissions": []}
    assert {(d.direction, d.approved_size, d.expires_at) for d in saved.decisions} == {
        ("flat", 0.0, None)
    }


def fail(*args: Any) -> None:
    raise RuntimeError("Alpaca is down")


def test_failure_before_execution_sends_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, cycle_id, calls = cycle_run(monkeypatch, forecast_universe=fail)

    assert calls == []
    saved = load_cycle(engine, cycle_id)
    assert (saved.status, saved.error) == ("failed", "RuntimeError: Alpaca is down")
    assert saved.finished_at is not None and saved.decisions == []


def test_failure_during_execution_keeps_the_decisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, cycle_id, _ = cycle_run(monkeypatch, execute=fail)

    saved = load_cycle(engine, cycle_id)
    assert saved.status == "failed"
    assert len(saved.decisions) == len(UNIVERSE)


def test_failure_after_orders_went_out_keeps_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # SPY's order filled, then the next symbol failed: the journal keeps SPY's order, and
    # the cycle's decisions stand as theses, since the positions now follow them.
    def execute(*args: Any, trades: list[TradeOrder], **kwargs: Any) -> None:
        trades.append(
            TradeOrder(
                client_order_id="kelly-1-SPY-0-buy-80",
                symbol="SPY",
                side="buy",
                qty=80,
                status="filled",
                fills=[],
            )
        )
        raise RuntimeError("insufficient buying power")

    engine, cycle_id, _ = cycle_run(monkeypatch, execute=execute)

    saved = load_cycle(engine, cycle_id)
    assert saved.status == "failed_after_orders"
    assert [o.client_order_id for o in saved.orders] == ["kelly-1-SPY-0-buy-80"]
    assert latest_theses(engine)["SPY"].cycle_id == cycle_id


def test_stops_filled_since_the_last_cycle_are_journaled_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The first cycle finds SPY's stop filled; the next one is told of it again, and of
    # a new one, but saves only the new one.
    engine, first, _ = cycle_run(monkeypatch, stops=("abc",))
    _, second, _ = cycle_run(monkeypatch, engine=engine, stops=("abc", "def"))

    saved = load_cycle(engine, first)
    stop, order = saved.orders  # found before the decision, then the cycle's trade
    assert (stop.client_order_id, stop.side, stop.qty) == ("stop-abc", "sell", 10)
    [fill] = stop.fills
    assert (fill.qty, fill.price) == (10, Decimal("99.00"))
    assert order.client_order_id.startswith("kelly-")
    assert "book_read_at" in saved.inputs
    stops = [o for o in load_cycle(engine, second).orders if o.symbol == "SPY"]
    assert [
        o.client_order_id for o in stops if o.client_order_id.startswith("stop")
    ] == ["stop-def"]


def test_an_order_only_alpaca_knows_is_journaled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The time limit fired while an order waited for its fill: the journal has no order,
    # Alpaca does. It is journaled, and the cycle sent orders: no rerun (D-056).
    asked: list[int] = []

    def missed_orders(
        client: Any, cycle_id: int, since: datetime, journaled: set[str]
    ) -> list[TradeOrder]:
        asked.append(cycle_id)
        cid = f"kelly-{cycle_id}-SPY-0-buy-80"
        return [
            TradeOrder(
                client_order_id=cid,
                symbol="SPY",
                side="buy",
                qty=80,
                status="filled",
                fills=[],
            )
        ]

    engine, cycle_id, _ = cycle_run(
        monkeypatch, execute=fail, missed_orders=missed_orders
    )

    saved = load_cycle(engine, cycle_id)
    assert saved.status == "failed_after_orders"
    assert [o.client_order_id for o in saved.orders] == [
        f"kelly-{cycle_id}-SPY-0-buy-80"
    ]
    assert asked == [cycle_id]


def test_a_stop_alone_is_not_an_order_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    # The cycle journaled a stop, then failed before sending anything: it failed, its
    # decisions are no theses.
    engine, cycle_id, _ = cycle_run(monkeypatch, stops=("abc",), execute=fail)

    saved = load_cycle(engine, cycle_id)
    assert saved.status == "failed"
    assert [o.client_order_id for o in saved.orders] == ["stop-abc"]


def test_a_failed_stop_read_does_not_stop_the_cycle(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    engine, cycle_id, [_] = cycle_run(monkeypatch, filled_stops=fail)

    saved = load_cycle(engine, cycle_id)
    assert saved.status == "done"
    assert [o.client_order_id for o in saved.orders] == [
        f"kelly-{cycle_id}-SPY-0-buy-80"
    ]
    assert "stop fills not read" in caplog.text


def test_failed_decision_keeps_its_conversation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Mistral never submitted: the journal keeps the prompt and what it wrote (D-047).
    def decide_book(*args: Any) -> None:
        messages = args[-1]
        messages += [
            {"role": "system", "content": "the system prompt"},
            {"role": "user", "content": "the prompt"},
            {"role": "assistant", "content": "SPY looks good."},
        ]
        raise ValueError("Mistral ended without submitting its targets")

    engine, cycle_id, calls = cycle_run(monkeypatch, decide_book=decide_book)

    assert calls == []
    saved = load_cycle(engine, cycle_id)
    assert saved.status == "failed" and saved.prompt == "the prompt"
    assert saved.inputs["signals"]["SPY"]["p_up"] == 0.62  # what Kelly saw, kept too
    assert saved.llm_output == {
        "submissions": [],
        "transcript": [{"role": "assistant", "content": "SPY looks good."}],
    }


def test_cycle_past_its_time_limit_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    # A call that hangs, as an Alpaca request can: it has no timeout of its own.
    monkeypatch.setattr(cycle, "TIME_LIMIT", 0.05)

    engine, cycle_id, calls = cycle_run(
        monkeypatch, forecast_universe=lambda *args: time.sleep(5)
    )

    assert calls == []
    saved = load_cycle(engine, cycle_id)
    assert (saved.status, saved.error) == (
        "failed",
        "CycleTimeout: over the time limit of 0.05 s",
    )
    assert signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0)  # no alarm left behind


def test_dry_run_cycle_is_no_thesis(monkeypatch: pytest.MonkeyPatch) -> None:
    # Its decisions took no position: the next cycle must not hold them as theses.
    engine, cycle_id, [call] = cycle_run(monkeypatch, dry_run=True)

    assert call["dry_run"] is True
    assert load_cycle(engine, cycle_id).status == "dry_run"
    assert latest_theses(engine) == {}


def test_summary_reads_in_a_few_lines() -> None:
    journaled = Cycle(
        id=7,
        started_at=NOW,
        finished_at=datetime(2026, 12, 8, 15, 23, 12, tzinfo=UTC),
        status="done",
        decisions=[
            Decision(
                **SPY_LONG.model_dump(),
                approved_size=0.08,
                approved_direction="long",
                risk_note="cut",
            ),
            # Proposed flat, kept short by the risk engine: the market was closed.
            Decision(
                **FLATS[0].model_dump(),
                approved_size=0.032,
                approved_direction="short",
                risk_note="kept at -0.0320: market closed",
            ),
            Decision(
                **FLATS[1].model_dump(), approved_size=0.0, approved_direction="flat"
            ),
        ],
        orders=[
            TradeOrder(
                client_order_id="kelly-7-SPY-0-buy-80",
                symbol="SPY",
                side="buy",
                qty=80,
                status="canceled",
                fills=[Fill(filled_at=NOW, qty=30, price=Decimal("100.10"))],
            )
        ],
    )

    assert cycle.summary(journaled) == (
        "cycle 7 done in 132 s\n"
        "  SPY   long   10.0% -> long    8.0%  cut\n"
        "  QQQ   flat    0.0% -> short   3.2%  kept at -0.0320: market closed\n"
        "  flat: XLK\n"
        "  order SPY buy 80: canceled, 30 filled"
    )


def test_cycle_logs_its_steps_and_summary(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="kelly.cycle")

    _, cycle_id, _ = cycle_run(monkeypatch)

    messages = [r.getMessage() for r in caplog.records]
    assert messages[0] == f"cycle {cycle_id} started"
    assert "equity 100000.00, 0 positions, market open" in messages
    assert "sending orders" in messages
    assert messages[-1].startswith(f"cycle {cycle_id} done in ")


def test_decision_records_the_side_the_risk_engine_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The LLM closes SPY, but the market is closed: the risk engine keeps the short.
    flat_spy = no_edge("SPY", 0.5)
    kept = Verdict(
        symbol="SPY",
        direction="short",
        size=0.0,
        approved_size=0.032,
        notes=["kept at -0.0320: market closed"],
    )
    decided = (
        "the prompt",
        Targets(targets=[flat_spy, *FLATS]),
        [Submission(targets=[flat_spy], verdicts=[kept])],
    )

    engine, cycle_id, _ = cycle_run(
        monkeypatch, market_open=False, decide_book=lambda *args: decided
    )

    spy = next(d for d in load_cycle(engine, cycle_id).decisions if d.symbol == "SPY")
    assert (spy.direction, spy.approved_direction, spy.approved_size) == (
        "flat",
        "short",
        0.032,
    )
