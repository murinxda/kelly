import subprocess
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal

from kelly.data.market_data import Quote
from kelly.execution.planning import (
    PlannedOrder,
    check_prices,
    limit_price,
    plan_orders,
    target_shares,
)
from kelly.risk.engine import Verdict

EQUITY = 100_000.0


def verdict(symbol: str, weight: float) -> Verdict:
    """A verdict approving a signed weight: negative is a short."""
    direction = "long" if weight > 0 else "short" if weight < 0 else "flat"
    return Verdict(
        symbol=symbol, direction=direction, size=abs(weight), approved_size=abs(weight)
    )


def plan(
    *verdicts: Verdict,
    current: Mapping[str, int] | None = None,
    borrowable: tuple[str, ...] = ("SPY", "NVDA"),
) -> tuple[list[PlannedOrder], list[str]]:
    # Every price at 100: 0.10 of equity is 100 shares.
    return plan_orders(
        list(verdicts),
        equity=EQUITY,
        prices={v.symbol: 100.0 for v in verdicts},
        current=current or {},
        borrowable=borrowable,
    )


def buy(symbol: str, qty: int, opens: bool = True) -> PlannedOrder:
    return PlannedOrder(symbol=symbol, side="buy", qty=qty, opens=opens)


def sell(symbol: str, qty: int, opens: bool = True) -> PlannedOrder:
    return PlannedOrder(symbol=symbol, side="sell", qty=qty, opens=opens)


def test_shares_round_toward_zero() -> None:
    # 0.10 of 100,000 at 333.33 is 30.0003 shares; a short of the same is -30.
    assert target_shares(verdict("SPY", 0.10), EQUITY, 333.33) == 30
    assert target_shares(verdict("SPY", -0.10), EQUITY, 333.33) == -30


def test_opening_a_long_and_a_short() -> None:
    orders, notes = plan(verdict("SPY", 0.10), verdict("NVDA", -0.05))

    assert orders == [buy("SPY", 100), sell("NVDA", 50)]
    assert notes == []


def test_reductions_go_before_openings() -> None:
    orders, _ = plan(
        verdict("SPY", 0.15), verdict("NVDA", 0.0), current={"SPY": 50, "NVDA": 80}
    )

    assert orders == [sell("NVDA", 80, opens=False), buy("SPY", 100)]


def test_a_flip_is_a_close_then_an_open() -> None:
    orders, _ = plan(verdict("SPY", -0.05), current={"SPY": 80})

    assert orders == [sell("SPY", 80, opens=False), sell("SPY", 50)]


def test_reducing_a_short_buys_back() -> None:
    orders, _ = plan(verdict("NVDA", -0.05), current={"NVDA": -120})

    assert orders == [buy("NVDA", 70, opens=False)]


def test_small_change_is_skipped_but_a_small_close_is_not() -> None:
    # 10 shares at 100 is 0.01 of equity: below the minimum trade of 0.02.
    orders, _ = plan(
        verdict("SPY", 0.11), verdict("NVDA", 0.0), current={"SPY": 100, "NVDA": 10}
    )

    assert orders == [sell("NVDA", 10, opens=False)]


def test_no_short_on_a_symbol_hard_to_borrow() -> None:
    orders, notes = plan(verdict("XLE", -0.05), borrowable=())

    assert orders == []
    assert notes == ["XLE: not easy to borrow, no short opened or grown"]


def test_hard_to_borrow_flip_only_closes_the_long() -> None:
    orders, _ = plan(verdict("XLE", -0.05), current={"XLE": 80}, borrowable=())

    assert orders == [sell("XLE", 80, opens=False)]


def test_hard_to_borrow_short_held_can_still_shrink() -> None:
    orders, notes = plan(verdict("XLE", -0.05), current={"XLE": -80}, borrowable=())

    assert orders == [buy("XLE", 30, opens=False)]
    assert notes == []


def test_position_already_on_target_sends_nothing() -> None:
    assert plan(verdict("SPY", 0.10), current={"SPY": 100}) == ([], [])


def quote(symbol: str, bid: float, ask: float) -> Quote:
    return Quote(
        symbol=symbol, bid=bid, ask=ask, timestamp=datetime(2026, 12, 8, 15, tzinfo=UTC)
    )


def checked(
    orders: list[PlannedOrder], *quotes: Quote
) -> tuple[list[PlannedOrder], list[str]]:
    # Decided at 100, forecast range 4%: a move beyond 1% skips an opening.
    symbols = {o.symbol for o in orders}
    return check_prices(
        orders,
        decided={s: 100.0 for s in symbols},
        quotes={q.symbol: q for q in quotes},
        range_width={s: 0.04 for s in symbols},
    )


def test_opening_goes_when_the_price_barely_moved() -> None:
    assert checked([buy("SPY", 100)], quote("SPY", 100.4, 100.6)) == (
        [buy("SPY", 100)],
        [],
    )


def test_opening_is_skipped_when_the_price_moved_too_far() -> None:
    # Mid 101.5: +1.5%, beyond a quarter of the 4% range. Down as much would skip too.
    kept, notes = checked([buy("SPY", 100)], quote("SPY", 101.4, 101.6))

    assert kept == []
    [note] = notes
    assert note == (
        "SPY: price moved +1.50% since the decision, beyond 1.00% (0.25 of its"
        " forecast range), opening skipped"
    )
    assert checked([buy("SPY", 100)], quote("SPY", 98.4, 98.6))[0] == []


def test_a_close_goes_whatever_the_price() -> None:
    # A flip: the close goes, the opening on the other side waits.
    orders = [sell("SPY", 80, opens=False), sell("SPY", 50)]

    kept, _ = checked(orders, quote("SPY", 90.0, 90.2))

    assert kept == [sell("SPY", 80, opens=False)]


def test_opening_without_a_usable_quote_is_skipped() -> None:
    # IEX can show no order on one side: a bid or ask of 0.
    kept, notes = checked([buy("SPY", 100), buy("NVDA", 10)], quote("SPY", 0.0, 100.5))

    assert kept == []
    assert notes == [
        "SPY: no usable live quote, opening skipped",
        "NVDA: no usable live quote, opening skipped",
    ]


def test_limit_is_past_the_quote_by_half_the_spread() -> None:
    # A 20-cent spread: half of it (10 cents) is above the 0.05% floor (5 cents).
    q = quote("SPY", 100.00, 100.20)

    assert limit_price("buy", q) == Decimal("100.30")
    assert limit_price("sell", q) == Decimal("99.90")


def test_one_cent_spread_gets_the_minimum_buffer() -> None:
    # Half a cent is less than 0.05% of 600 (30 cents): the floor applies, rounded away
    # from the quote.
    q = quote("SPY", 600.00, 600.01)

    assert limit_price("buy", q) == Decimal("600.32")
    assert limit_price("sell", q) == Decimal("599.69")


def test_limit_has_no_float_rounding_error() -> None:
    # In floats, 100.05 + 0.05 is 100.10000000000001: rounded up, 100.11.
    assert limit_price("buy", quote("SPY", 99.95, 100.05)) == Decimal("100.10")


def test_no_usable_quote_means_a_market_order() -> None:
    assert limit_price("sell", quote("SPY", 0.0, 100.05)) is None


def test_sub_dollar_price_refused_even_under_python_O() -> None:
    # The checks that protect money are errors, not asserts: `python -O` drops asserts.
    code = (
        "from datetime import UTC, datetime\n"
        "from kelly.data.market_data import Quote\n"
        "from kelly.execution.planning import limit_price\n"
        "limit_price('buy', Quote(symbol='X', bid=0.5, ask=0.6,"
        " timestamp=datetime.now(UTC)))\n"
    )
    run = subprocess.run(
        [sys.executable, "-O", "-c", code], check=False, capture_output=True, text=True
    )
    assert run.returncode != 0
    assert "sub-dollar prices need 4 decimals" in run.stderr
