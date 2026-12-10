from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest

from kelly.benchmark import compound, net_exposure, segments, traded_cycles
from kelly.journal import Cycle, Fill, TradeOrder, make_engine, save_cycle

FILLED_AT = datetime(2026, 12, 9, 14, 21, tzinfo=UTC)


def held(symbol: str, market_value: float) -> dict[str, Any]:
    """A position as the cycle recorded it: market_value is negative for a short."""
    return {"symbol": symbol, "market_value": market_value}


def order(symbol: str, side: str, qty: int, filled: int, price: str) -> TradeOrder:
    """An order that filled `filled` of its `qty` shares at `price`."""
    fills = (
        [Fill(filled_at=FILLED_AT, qty=filled, price=Decimal(price))] if filled else []
    )
    return TradeOrder(
        client_order_id=f"kelly-1-{symbol}-0-{side}-{qty}",
        symbol=symbol,
        side=side,
        qty=qty,
        status="filled" if filled == qty else "canceled",
        fills=fills,
    )


def cycle(
    hour: int,
    equity: float,
    spy: float,
    positions: list[dict[str, Any]] | None = None,
    orders: list[TradeOrder] | None = None,
    status: str = "done",
) -> Cycle:
    return Cycle(
        started_at=datetime(2026, 12, 9, hour, 20, tzinfo=UTC),
        status=status,
        inputs={
            "equity": equity,
            "signals": {"SPY": {"price": spy}},
            "positions": positions or [],
        },
        decisions=[],
        orders=orders or [],
    )


def test_net_exposure_is_the_book_plus_what_filled() -> None:
    # Long SPY $10,000 and short XLE $4,000 found; a buy of 10 QQQ filled 6 at $500.
    c = cycle(
        14,
        100_000,
        700,
        [held("SPY", 10_000), held("XLE", -4_000)],
        [order("QQQ", "buy", 10, 6, "500.00")],
    )

    assert net_exposure(c) == pytest.approx(0.09)  # +10% - 4% + 3%, not the 5% asked


def test_net_exposure_ignores_what_did_not_fill() -> None:
    # An opening skipped or a dry run sends nothing; an IOC order may fill nothing: the
    # book stays as it was, whatever the risk engine approved.
    c = cycle(14, 100_000, 700, [held("SPY", 10_000)], [order("QQQ", "buy", 10, 0, "")])

    assert net_exposure(c) == pytest.approx(0.10)


def test_a_sell_takes_away() -> None:
    # Closing the long SPY: a sell of its 14 shares at $714.
    c = cycle(
        14,
        100_000,
        700,
        [held("SPY", 10_000)],
        [order("SPY", "sell", 14, 14, "714.00")],
    )

    assert net_exposure(c) == pytest.approx(0.00004)


def test_no_book_recorded_has_no_exposure() -> None:
    c = cycle(14, 100_000, 700)
    del c.inputs["positions"]

    assert net_exposure(c) is None
    assert segments([c, cycle(16, 101_000, 707)]) == []


def test_segments_compare_kelly_with_spy_at_its_exposure() -> None:
    first = cycle(14, 100_000, 700, orders=[order("QQQ", "buy", 100, 100, "500.00")])
    second = cycle(
        16,
        101_000,
        707,
        [held("QQQ", 50_500)],
        [order("QQQ", "sell", 100, 100, "505.00")],
    )
    third = cycle(19, 100_500, 714)

    one, two = segments([first, second, third])

    # SPY +1%; Kelly 50% long: the benchmark makes +0.5%, Kelly made +1%.
    assert (one.exposure, one.spy) == (0.5, pytest.approx(0.01))
    assert one.benchmark == pytest.approx(0.005)
    assert one.kelly == pytest.approx(0.01)
    # Flat after the sell: the benchmark holds nothing, Kelly lost 0.495%.
    assert two.exposure == pytest.approx(0.0)
    assert two.benchmark == pytest.approx(0.0)
    assert two.kelly == pytest.approx(100_500 / 101_000 - 1)


def test_segments_skip_a_cycle_without_spy() -> None:
    no_spy = cycle(16, 101_000, 707)
    no_spy.inputs["signals"] = {}

    assert segments([cycle(14, 100_000, 700), no_spy]) == []


def test_compound() -> None:
    assert compound([0.1, -0.1]) == pytest.approx(-0.01)
    assert compound([]) == 0.0


def test_traded_cycles_load_their_fills_and_leave_dry_runs_out() -> None:
    engine = make_engine("sqlite://")
    save_cycle(engine, cycle(14, 100_000, 700, status="dry_run"))
    save_cycle(
        engine,
        cycle(16, 100_000, 700, orders=[order("SPY", "buy", 14, 14, "714.00")]),
    )

    [c] = traded_cycles(engine)
    assert c.status == "done" and net_exposure(c) == pytest.approx(0.09996)
