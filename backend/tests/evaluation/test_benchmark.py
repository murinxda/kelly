from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pandas as pd
import pytest

from kelly.evaluation.benchmark import compound, net_exposure, segments, traded_cycles
from kelly.journal.models import Cycle, Fill, TradeOrder
from kelly.journal.queries import make_engine, save_cycle, stop_orders

FILLED_AT = datetime(2026, 12, 9, 14, 21, tzinfo=UTC)


def held(symbol: str, market_value: float, qty: float = 0.0) -> dict[str, Any]:
    """A position as the cycle recorded it: market_value is negative for a short."""
    return {"symbol": symbol, "qty": qty, "market_value": market_value}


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


def stop(
    side: str,
    qty: int,
    price: str,
    hour: int,
    minute: int = 10,
    symbol: str = "SPY",
) -> TradeOrder:
    """A trailing stop that filled at Alpaca at hour:minute on 2026-12-09."""
    return TradeOrder(
        client_order_id=f"stop-{side}-{hour}-{minute}",
        symbol=symbol,
        side=side,
        qty=qty,
        status="filled",
        fills=[
            Fill(
                filled_at=datetime(2026, 12, 9, hour, minute, tzinfo=UTC),
                qty=qty,
                price=Decimal(price),
            )
        ],
    )


def bar_closes(prices: dict[tuple[str, int], float]) -> Any:
    """The closes of the 2026-12-09 bars, keyed by (symbol, bar start hour in UTC)."""

    def closes(symbols: tuple[str, ...], bar_starts: pd.DatetimeIndex) -> pd.Series:
        found = [(s, t) for s in symbols for t in bar_starts if (s, t.hour) in prices]
        if not found:  # what remembered gives when nothing is found
            return pd.Series(dtype=float)
        return pd.Series(
            [prices[(s, t.hour)] for s, t in found],
            index=pd.MultiIndex.from_tuples(found),
        )

    return closes


def long_spy() -> Cycle:
    """70 SPY shares at $700 ($49,000) out of $100,000: 49% long."""
    return cycle(14, 100_000, 700, [held("SPY", 49_000, 70)])


def test_a_stop_takes_its_shares_out_of_the_exposure() -> None:
    # At 15:10 the stop sells the 70 shares, in the 15:00 bar that closed at 714: no share
    # left, no exposure. The benchmark made 49% of +2%, then nothing.
    sold = stop("sell", 70, "714.00", 15)

    [one] = segments(
        [long_spy(), cycle(17, 100_980, 721)], [sold], bar_closes({("SPY", 15): 714})
    )

    assert one.exposure == 0.49 and one.stops == 1
    assert one.benchmark == pytest.approx(0.49 * 0.02)
    # Without the stop the benchmark would have kept 49% to the end: +1.47%.
    [kept] = segments([long_spy(), cycle(17, 100_980, 721)])
    assert kept.benchmark == pytest.approx(0.49 * 0.03) and kept.stops == 0


def test_a_stop_on_a_loser_leaves_no_exposure() -> None:
    # Sold 5% below the price the exposure was counted at: still no share left.
    [one] = segments(
        [long_spy(), cycle(17, 97_550, 680)],
        [stop("sell", 70, "665.00", 15)],
        bar_closes({("SPY", 15): 665}),
    )

    assert one.benchmark == pytest.approx(0.49 * (665 / 700 - 1))


def test_a_partial_stop_leaves_its_other_shares_at_the_price_then() -> None:
    # 30 of the 70 shares sold at $714: 40 left, worth 40 x 714 out of the equity then.
    [one] = segments(
        [long_spy(), cycle(17, 100_980, 721)],
        [stop("sell", 30, "714.00", 15)],
        bar_closes({("SPY", 15): 714}),
    )

    cash = 100_000 - 49_000 + 30 * 714
    after = 40 * 714 / (cash + 40 * 714)
    assert one.benchmark == pytest.approx(1.0098 * (1 + after * (721 / 714 - 1)) - 1)


def test_a_short_stopped_raises_the_exposure() -> None:
    # 28 shares short ($19,600): the stop buys them back, nothing left.
    first = cycle(14, 100_000, 700, [held("SPY", -19_600, -28)])
    [one] = segments(
        [first, cycle(17, 99_600, 707)],
        [stop("buy", 28, "714.00", 15)],
        bar_closes({("SPY", 15): 714}),
    )

    assert one.benchmark == pytest.approx(-0.196 * 0.02)


def test_the_other_positions_count_at_their_price_then() -> None:
    # Long 70 SPY and short 100 XLE at $50: 44% net. XLE's stop buys back at $55 when
    # SPY is at 707: the exposure left is 70 SPY at 707 over the equity then.
    first = cycle(
        14, 100_000, 700, [held("SPY", 49_000, 70), held("XLE", -5_000, -100)]
    )
    [one] = segments(
        [first, cycle(17, 100_000, 714)],
        [stop("buy", 100, "55.00", 15, symbol="XLE")],
        bar_closes({("SPY", 15): 707, ("XLE", 15): 55}),
    )

    cash = 100_000 - 44_000 - 100 * 55
    after = 70 * 707 / (cash + 70 * 707)
    assert one.benchmark == pytest.approx(1.0044 * (1 + after * (714 / 707 - 1)) - 1)


def test_stops_outside_the_segment_are_left_out() -> None:
    # The 14:10 stop filled before the first cycle read the book (already out of its
    # positions); the 17:30 one after the second read it (it counts from the next one).
    first = long_spy()
    second = cycle(17, 100_500, 707)
    second.inputs["book_read_at"] = "2026-12-09T17:25:00+00:00"
    stops = [stop("sell", 70, "699.00", 14), stop("sell", 70, "707.00", 17, 30)]

    closes = bar_closes({("SPY", 14): 699, ("SPY", 17): 707})
    [one] = segments([first, second], stops, closes)

    assert one.stops == 0 and one.benchmark == pytest.approx(0.49 * 0.01)


def test_a_stop_whose_bar_has_not_closed_is_priced_at_the_next_cycle() -> None:
    [one] = segments(
        [long_spy(), cycle(15, 100_500, 707)],
        [stop("sell", 70, "706.00", 15, 5)],
        bar_closes({}),
    )

    assert one.stops == 1 and one.benchmark == pytest.approx(0.49 * 0.01)


def test_net_exposure_leaves_out_a_stop_the_cycle_journaled() -> None:
    # The stop filled before the cycle read its book: the positions already lack it.
    c = cycle(14, 100_000, 700, [held("SPY", 10_000)], [stop("sell", 70, "714.00", 13)])

    assert net_exposure(c) == pytest.approx(0.10)


def test_stop_orders_are_read_whichever_cycle_found_them() -> None:
    engine = make_engine("sqlite://")
    found = cycle(16, 100_000, 700, orders=[stop("sell", 70, "714.00", 15)])
    found.status = "dry_run"  # a dry run journals stops too: they happened
    save_cycle(engine, found)
    save_cycle(
        engine,
        cycle(17, 100_000, 700, orders=[order("SPY", "buy", 14, 14, "714.00")]),
    )

    [s] = stop_orders(engine)
    assert s.client_order_id == "stop-sell-15-10" and s.fills[0].qty == 70
