from collections.abc import Mapping

from kelly.execution import PlannedOrder, plan_orders, target_shares
from kelly.risk import Verdict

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
