import pytest

from kelly.risk.stops import (
    RestingStop,
    StopOrder,
    after_trade,
    before_trade,
    trail_percent,
)

STOP = RestingStop(order_id="s1", qty=10, side="sell", trail_percent=3.0)


def test_trail_percent_is_the_initial_stop_distance() -> None:
    assert trail_percent(entry=200.0, stop=195.0) == 2.5  # long
    assert trail_percent(entry=200.0, stop=205.0) == 2.5  # short
    assert trail_percent(entry=100.0, stop=96.6667) == 3.33  # Alpaca takes 2 decimals


def test_before_a_close_the_stop_is_cancelled() -> None:
    assert before_trade(10, 0, STOP) == StopOrder(action="cancel", order_id="s1")


def test_before_a_flip_the_stop_is_cancelled() -> None:
    # Long 10 to short 5: the sell stop would hold the shares the sell needs.
    assert before_trade(10, -5, STOP) == StopOrder(action="cancel", order_id="s1")


def test_before_a_reduction_the_stop_shrinks() -> None:
    assert before_trade(10, 4, STOP) == StopOrder(action="resize", order_id="s1", qty=4)


def test_before_an_add_or_an_opening_nothing_changes() -> None:
    assert before_trade(10, 15, STOP) is None
    assert before_trade(0, 15, None) is None


def test_after_an_opening_a_stop_is_placed() -> None:
    assert after_trade(-7, None, new_trail_percent=2.5) == StopOrder(
        action="place", qty=7, side="buy", trail_percent=2.5
    )


def test_after_an_add_the_stop_grows_and_keeps_its_trail() -> None:
    assert after_trade(15, STOP, new_trail_percent=None) == StopOrder(
        action="resize", order_id="s1", qty=15
    )


def test_after_a_partial_fill_the_stop_matches_the_position() -> None:
    # Asked for 15 shares, the IOC order filled 12: the stop covers the 12 held.
    assert after_trade(12, None, new_trail_percent=2.5) == StopOrder(
        action="place", qty=12, side="sell", trail_percent=2.5
    )


def test_after_a_close_a_stop_left_over_is_cancelled() -> None:
    assert after_trade(0, STOP, None) == StopOrder(action="cancel", order_id="s1")
    assert after_trade(0, None, None) is None


def test_a_matching_stop_is_left_alone() -> None:
    assert after_trade(10, STOP, None) is None


def test_after_a_failed_close_the_stop_goes_back_with_its_trail() -> None:
    # before_trade cancelled the stop on a close of 10 shares; the sell did not fill.
    assert after_trade(10, None, None, cancelled=STOP) == StopOrder(
        action="place", qty=10, side="sell", trail_percent=3.0
    )


def test_after_a_partly_filled_close_the_rest_is_protected() -> None:
    assert after_trade(6, None, None, cancelled=STOP) == StopOrder(
        action="place", qty=6, side="sell", trail_percent=3.0
    )


def test_after_a_flip_the_new_side_gets_its_own_trail() -> None:
    # Long 10 flipped to short 5: the cancelled sell stop does not protect a short.
    assert after_trade(-5, None, new_trail_percent=2.5, cancelled=STOP) == StopOrder(
        action="place", qty=5, side="buy", trail_percent=2.5
    )


def test_a_position_without_stop_or_trail_fails() -> None:
    with pytest.raises(ValueError, match="no stop and no trail"):
        after_trade(10, None, new_trail_percent=None)
