from collections.abc import Collection, Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

import pandas as pd
import pytest

from kelly.agent.decision import TargetPosition
from kelly.data.market_data import UNIVERSE
from kelly.risk.engine import (
    MAX_GROSS,
    MAX_NET,
    Verdict,
    apply_limits,
    deadline,
    initial_stop,
    review_book,
    verdict_text,
)


def target(
    symbol: str, direction: Literal["long", "short", "flat"], size: float
) -> TargetPosition:
    if direction == "flat":
        return TargetPosition(
            symbol=symbol, direction="flat", size=0, confidence=0.5, rationale="r"
        )
    stop, goal = (110, 90) if direction == "short" else (90, 110)
    return TargetPosition(
        symbol=symbol,
        direction=direction,
        size=size,
        confidence=0.6,
        rationale="r",
        thesis="t",
        invalidation=Decimal(stop),
        target=Decimal(goal),
        horizon_hours=7,
    )


def limits(
    targets: list[TargetPosition],
    *,
    current: Mapping[str, float],
    market_open: bool,
    p_up: Mapping[str, float] | None = None,
    expired: Collection[str] = (),
    fixed: Mapping[str, float] | None = None,
) -> list[Verdict]:
    """apply_limits where every target has the forecast on its side, unless `p_up` says
    otherwise: the tests of the limits are not about the direction check."""
    edges = {t.symbol: 0.4 if t.direction == "short" else 0.6 for t in targets}
    return apply_limits(
        targets,
        current=current,
        market_open=market_open,
        p_up={**edges, **(p_up or {})},
        expired=expired,
        fixed=fixed,
    )


def by_symbol(verdicts: list[Verdict]) -> dict[str, Verdict]:
    return {v.symbol: v for v in verdicts}


def gross(verdicts: list[Verdict]) -> float:
    return sum(v.approved_size for v in verdicts)


def net(verdicts: list[Verdict]) -> float:
    return sum(
        -v.approved_size if v.direction == "short" else v.approved_size
        for v in verdicts
    )


def test_book_within_limits_is_unchanged() -> None:
    verdicts = limits(
        [
            target("SPY", "long", 0.10),
            target("XLE", "short", 0.05),
            target("XLV", "flat", 0),
        ],
        current={},
        market_open=True,
    )

    assert [(v.approved_size, v.notes) for v in verdicts] == [
        (0.10, []),
        (0.05, []),
        (0, []),
    ]


def test_position_capped_at_15_percent() -> None:
    [nvda] = limits([target("NVDA", "short", 0.25)], current={}, market_open=True)

    assert nvda.approved_size == 0.15
    assert nvda.notes == ["cut from 0.2500 to 0.1500: at most 0.15 per symbol"]


def test_gross_exposure_shrinks_every_position_alike() -> None:
    # 8 positions at 0.15: gross 1.2, net 0.3 (5 longs, 3 shorts).
    targets = [target(s, "long", 0.15) for s in UNIVERSE[:5]] + [
        target(s, "short", 0.15) for s in UNIVERSE[5:8]
    ]

    verdicts = limits(targets, current={}, market_open=True)

    assert gross(verdicts) == pytest.approx(MAX_GROSS)
    assert {round(v.approved_size, 6) for v in verdicts} == {0.125}
    assert "gross exposure 1.2000 above 1.0" in verdicts[0].notes[0]


def test_net_exposure_shrinks_only_the_side_in_excess() -> None:
    # Longs 0.6, shorts 0.05: net 0.55, above 0.5 by 0.05.
    targets = [target(s, "long", 0.15) for s in UNIVERSE[:4]] + [
        target("NVDA", "short", 0.05)
    ]

    verdicts = by_symbol(limits(targets, current={}, market_open=True))

    assert net(list(verdicts.values())) == pytest.approx(MAX_NET)
    assert verdicts["SPY"].approved_size == pytest.approx(0.1375)
    assert verdicts["NVDA"].approved_size == 0.05  # the short side is untouched
    assert verdicts["NVDA"].notes == []


def test_positions_outside_the_universe_count() -> None:
    # Kelly cannot change a TSLA long at 0.45 of equity, but it uses net exposure.
    verdicts = limits(
        [target("SPY", "long", 0.10)],
        current={},
        market_open=True,
        fixed={"TSLA": 0.45},
    )

    [spy] = verdicts
    assert spy.approved_size == pytest.approx(0.05)
    assert "net exposure +0.5500 outside ±0.5" in spy.notes[0]


def test_fixed_positions_alone_above_the_limit_take_kelly_to_zero() -> None:
    [spy] = limits(
        [target("SPY", "long", 0.10)],
        current={},
        market_open=True,
        fixed={"TSLA": 0.60},
    )

    assert spy.approved_size == 0  # never negative: Kelly does not flip to compensate


def test_opening_trimmed_below_the_minimum_is_skipped() -> None:
    # Positions outside the universe take 0.99 gross: the 0.10 opening is cut to 0.01.
    [spy] = limits(
        [target("SPY", "long", 0.10)],
        current={},
        market_open=True,
        fixed={"TSLA": 0.495, "GME": -0.495},
    )

    assert (spy.direction, spy.approved_size) == ("flat", 0)
    assert spy.notes[-1] == "change below 0.02 after the limits"


def test_add_trimmed_below_the_minimum_keeps_the_position() -> None:
    # Asked 0.10 to 0.15; the gross trim leaves 0.11: an add of 0.01, skipped.
    [spy] = limits(
        [target("SPY", "long", 0.15)],
        current={"SPY": 0.10},
        market_open=True,
        fixed={"TSLA": 0.445, "GME": -0.445},
    )

    assert spy.approved_size == pytest.approx(0.10)
    assert spy.notes[-1] == "kept at +0.1000: change below 0.02 after the limits"


def test_small_opening_after_the_limits_is_kept_if_skipping_breaks_net() -> None:
    # Net is -0.495 with the fixed positions. Skipping SPY's 0.01 long would take it to
    # -0.505: the limit wins and SPY's trade goes through. Skipping XLE's 0.01 short
    # brings net back toward 0: skipped.
    spy, xle = limits(
        [target("SPY", "long", 0.10), target("XLE", "short", 0.10)],
        current={},
        market_open=True,
        fixed={"TSLA": -0.7375, "GME": 0.2425},
    )

    assert spy.approved_size == pytest.approx(0.01)
    assert (xle.direction, xle.approved_size) == ("flat", 0)


def test_rounding_error_at_a_limit_is_not_trimmed() -> None:
    # A book at exactly 1.0 gross, off by a float rounding error.
    targets = [target(s, "long", 0.15) for s in UNIVERSE[:3]] + [
        target(s, "short", 0.15) for s in UNIVERSE[3:6]
    ]
    targets.append(target(UNIVERSE[6], "long", 0.1 + 1e-12))

    assert all(v.notes == [] for v in limits(targets, current={}, market_open=True))


def test_market_closed_keeps_every_position() -> None:
    # Even a book above the limits is not trimmed: a trim is an order too.
    verdicts = limits(
        [target("SPY", "long", 0.25), target("NVDA", "flat", 0)],
        current={"SPY": 0.05, "NVDA": -0.10},
        market_open=False,
    )

    spy, nvda = verdicts
    assert (spy.direction, spy.approved_size) == ("long", 0.05)
    assert (nvda.direction, nvda.approved_size) == ("short", 0.10)
    assert nvda.notes == ["kept at -0.1000: market closed"]


def test_small_change_is_skipped() -> None:
    [spy] = limits(
        [target("SPY", "long", 0.11)], current={"SPY": 0.10}, market_open=True
    )

    assert spy.approved_size == 0.10
    assert spy.notes == ["kept at +0.1000: change below 0.02"]


def test_small_opening_is_skipped() -> None:
    [spy] = limits([target("SPY", "long", 0.01)], current={}, market_open=True)

    assert (spy.direction, spy.approved_size) == ("flat", 0)
    assert spy.notes == ["change below 0.02"]  # no "kept at +0.0000" for nothing held


def test_change_of_exactly_the_minimum_goes_through() -> None:
    # 0.12 - 0.10 is 0.019999999999999997 in floats.
    [spy] = limits(
        [target("SPY", "long", 0.12)], current={"SPY": 0.10}, market_open=True
    )

    assert spy.approved_size == 0.12
    assert spy.notes == []


def test_small_close_goes_through() -> None:
    [spy] = limits([target("SPY", "flat", 0)], current={"SPY": 0.01}, market_open=True)

    assert spy.approved_size == 0
    assert spy.notes == []


def test_limits_still_trim_a_kept_position() -> None:
    # SPY is kept at 0.16 (change 0.01), then the per-position cap cuts it to 0.15.
    [spy] = limits(
        [target("SPY", "long", 0.15)], current={"SPY": 0.16}, market_open=True
    )

    assert spy.approved_size == 0.15
    assert spy.notes == [
        "kept at +0.1600: change below 0.02",
        "cut from 0.1600 to 0.1500: at most 0.15 per symbol",
    ]


def test_opening_without_an_edge_is_refused() -> None:
    # The LLM saw NVDA because it holds it, then asked to short it at p_up 0.58.
    [spy, nvda] = limits(
        [target("SPY", "long", 0.10), target("NVDA", "short", 0.10)],
        current={},
        market_open=True,
        p_up={"SPY": 0.52, "NVDA": 0.58},
    )

    assert (spy.direction, spy.approved_size) == ("flat", 0)
    assert spy.notes == ["p_up 0.5200 gives no edge for a long"]
    assert (nvda.direction, nvda.approved_size) == ("flat", 0)


def test_add_without_an_edge_keeps_the_position() -> None:
    [spy] = limits(
        [target("SPY", "long", 0.12)],
        current={"SPY": 0.05},
        market_open=True,
        p_up={"SPY": 0.53},
    )

    assert (spy.direction, spy.approved_size) == ("long", 0.05)


def test_flip_without_an_edge_closes() -> None:
    # Long 0.10 asked to go short at p_up 0.48: the long is closed, no short opened.
    [spy] = limits(
        [target("SPY", "short", 0.10)],
        current={"SPY": 0.10},
        market_open=True,
        p_up={"SPY": 0.48},
    )

    assert (spy.direction, spy.approved_size) == ("flat", 0)


def test_keeping_or_reducing_needs_no_edge() -> None:
    [spy, nvda] = limits(
        [target("SPY", "long", 0.10), target("NVDA", "short", 0.05)],
        current={"SPY": 0.10, "NVDA": -0.10},
        market_open=True,
        p_up={"SPY": 0.50, "NVDA": 0.50},
    )

    assert spy.approved_size == 0.10
    assert nvda.approved_size == 0.05
    assert spy.notes == nvda.notes == []


def test_edge_at_the_threshold_is_enough() -> None:
    [spy, nvda] = limits(
        [target("SPY", "long", 0.10), target("NVDA", "short", 0.10)],
        current={},
        market_open=True,
        p_up={"SPY": 0.55, "NVDA": 0.45},
    )

    assert spy.approved_size == nvda.approved_size == 0.10


def test_expired_position_with_an_edge_is_kept() -> None:
    [spy] = limits(
        [target("SPY", "long", 0.10)],
        current={"SPY": 0.10},
        market_open=True,
        p_up={"SPY": 0.58},
        expired={"SPY"},
    )

    assert spy.approved_size == 0.10
    assert spy.notes == []


def test_expired_position_without_an_edge_is_closed() -> None:
    # Kept by the LLM, but past its horizon and p_up is back near 0.5.
    [spy] = limits(
        [target("SPY", "long", 0.10)],
        current={"SPY": 0.10},
        market_open=True,
        p_up={"SPY": 0.52},
        expired={"SPY"},
    )

    assert (spy.direction, spy.approved_size) == ("flat", 0)
    assert spy.notes == ["horizon passed, p_up 0.5200 gives no edge for a long"]


def test_expired_position_is_not_closed_while_the_market_is_closed() -> None:
    [spy] = limits(
        [target("SPY", "long", 0.10)],
        current={"SPY": 0.10},
        market_open=False,
        p_up={"SPY": 0.52},
        expired={"SPY"},
    )

    assert spy.approved_size == 0.10


SESSIONS = pd.DatetimeIndex(
    # Friday 13:00 to 15:00 and Monday 9:00 to 11:00, New York (UTC-5 in December).
    [f"2026-12-04 {h}:00" for h in (18, 19, 20)]
    + [f"2026-12-07 {h}:00" for h in (14, 15, 16)],
    tz="UTC",
)


def test_deadline_counts_session_hours_only() -> None:
    # Opened Friday 13:30 New York, horizon 4 h: Friday 14:00 and 15:00, Monday 9:00
    # and 10:00. The weekend does not count.
    opened = datetime(2026, 12, 4, 18, 30, tzinfo=UTC)

    assert deadline(opened, 4, SESSIONS) == datetime(2026, 12, 7, 15, tzinfo=UTC)


def test_deadline_beyond_the_calendar_fails() -> None:
    opened = datetime(2026, 12, 4, 18, 30, tzinfo=UTC)

    with pytest.raises(ValueError, match="5 session hours"):
        deadline(opened, 6, SESSIONS)


def forecast(low: float, high: float) -> pd.DataFrame:
    # Three hours ahead, 10% / 50% / 90% quantiles. The second hour is the one tested;
    # the third is wider, to check the position's horizon is the one read.
    return pd.DataFrame(
        [[99.0, 100.0, 101.0], [low, 100.0, high], [80.0, 100.0, 120.0]],
        index=[1, 2, 3],
        columns=[0.1, 0.5, 0.9],
    )


def test_long_stop_at_the_agent_invalidation() -> None:
    # Noise down to 97, max loss down to 95: an invalidation at 96 is kept.
    stop = initial_stop("long", 100.0, forecast(97.0, 103.0), 2, invalidation=96.0)

    assert stop.price == 96.0
    assert stop.note == "stop at the agent's invalidation 96.00"


def test_long_stop_inside_the_noise_moves_below_it() -> None:
    # The first real call put stops at 0.3% against a much wider range.
    stop = initial_stop("long", 100.0, forecast(97.0, 103.0), 2, invalidation=99.7)

    assert stop.price == 97.0
    assert stop.note == "invalidation 99.70 moved to 97.00: the forecast noise"


def test_invalidation_on_the_noise_to_the_cent_is_the_agent_s() -> None:
    # Cycle 2 in production: the noise ended at 717.448 and the agent wrote 717.45, the
    # bound as the prompt shows it. Not "invalidation 717.45 moved to 717.45".
    stop = initial_stop("long", 100.0, forecast(96.998, 103.0), 2, invalidation=97.0)

    assert stop.price == 97.0
    assert stop.note == "stop at the agent's invalidation 97.00"


def test_long_stop_beyond_the_max_loss_moves_up_to_it() -> None:
    stop = initial_stop("long", 100.0, forecast(97.0, 103.0), 2, invalidation=90.0)

    assert stop.price == pytest.approx(95.0)
    assert "moved to 95.00: the max loss of 0.05" in stop.note


def test_short_stop_mirrors_the_long() -> None:
    def short(invalidation: float) -> float | None:
        return initial_stop(
            "short", 100.0, forecast(97.0, 103.0), 2, invalidation
        ).price

    assert short(104.0) == 104.0  # kept
    assert short(100.5) == 103.0  # inside the noise: moved above it
    assert short(110.0) == pytest.approx(105.0)  # beyond the max loss: moved to it


def test_noise_wider_than_the_max_loss_is_refused() -> None:
    # NVDA on 2026-12-07: an 80% range of about 21%.
    stop = initial_stop("long", 100.0, forecast(90.0, 110.0), 2, invalidation=96.0)

    assert stop.price is None
    assert stop.note.startswith("refused: the forecast noise reaches 90.00, 10.0%")


def test_horizon_longer_than_the_forecast_reads_its_last_hour() -> None:
    # The last hour's range (80 to 120) is wider than the max loss.
    assert initial_stop("long", 100.0, forecast(97.0, 103.0), 24, 96.0).price is None


def test_stop_too_close_to_the_entry_price_is_refused() -> None:
    # A forecast whose 10% quantile is barely below the entry leaves no room for a stop.
    stop = initial_stop("long", 100.0, forecast(99.95, 103.0), 2, invalidation=99.99)

    assert stop.price is None
    assert stop.note == "refused: stop 99.95 within 0.1% of the entry price 100.00"


def test_stop_at_the_minimum_distance_is_kept() -> None:
    stop = initial_stop("long", 100.0, forecast(99.9, 103.0), 2, invalidation=99.95)

    assert stop.price == 99.9


def noise(low: float, high: float) -> pd.DataFrame:
    """A one-hour forecast: its 10% and 90% quantiles are the noise around 100."""
    return pd.DataFrame([[low, 100.0, high]], index=[1], columns=[0.1, 0.5, 0.9])


def review(
    targets: list[TargetPosition],
    current: Mapping[str, float] | None = None,
    wide: Collection[str] = (),
    p_up: Mapping[str, float] | None = None,
    market_open: bool = True,
) -> list[Verdict]:
    """review_book with every price at 100 and a 97-103 forecast, except the `wide`
    symbols (90-110: noise beyond the max loss)."""
    edges = {t.symbol: 0.4 if t.direction == "short" else 0.6 for t in targets}
    return review_book(
        targets,
        current=current or {},
        market_open=market_open,
        p_up={**edges, **(p_up or {})},
        expired=(),
        entries={t.symbol: 100.0 for t in targets},
        forecasts={
            t.symbol: noise(90.0, 110.0) if t.symbol in wide else noise(97.0, 103.0)
            for t in targets
        },
    )


def test_an_opening_gets_its_initial_stop() -> None:
    # The agent's invalidation at 90 is beyond the max loss: moved up to 95.
    [spy] = review([target("SPY", "long", 0.10)])

    assert spy.approved_size == 0.10
    assert spy.stop_price == pytest.approx(95.0)
    # Measured from the reviewed price (100), so a fill at 101 cannot stretch it past 5%.
    assert spy.trail_percent == 5.0
    assert spy.notes == ["invalidation 90.00 moved to 95.00: the max loss of 0.05"]


def test_a_refused_opening_frees_room_for_the_others() -> None:
    # Gross 1.05 asked; NVDA is refused, so the others fit without being cut.
    targets = [target(s, "long", 0.15) for s in UNIVERSE[:4]] + [
        target(s, "short", 0.15) for s in UNIVERSE[4:7]
    ]
    refused = UNIVERSE[0]

    verdicts = by_symbol(review(targets, wide={refused}))

    assert verdicts[refused].approved_size == 0
    assert verdicts[refused].direction == "flat"
    assert verdicts[refused].size == 0.15  # what the agent asked
    assert verdicts[refused].notes[0].startswith("refused: the forecast noise")
    assert all(v.approved_size == 0.15 for s, v in verdicts.items() if s != refused)


def test_a_refused_flip_closes_the_position() -> None:
    [spy] = review([target("SPY", "long", 0.10)], current={"SPY": -0.10}, wide={"SPY"})

    assert (spy.direction, spy.approved_size, spy.stop_price) == ("flat", 0, None)


def test_an_add_keeps_its_trailing_stop() -> None:
    [spy] = review([target("SPY", "long", 0.10)], current={"SPY": 0.05})

    assert spy.approved_size == 0.10
    assert spy.stop_price is None
    assert spy.notes == []


def test_no_stop_for_an_opening_the_direction_check_refuses() -> None:
    [spy] = review([target("SPY", "long", 0.10)], p_up={"SPY": 0.52})

    assert (spy.approved_size, spy.stop_price) == (0, None)


def test_no_stop_while_the_market_is_closed() -> None:
    [spy] = review([target("SPY", "long", 0.10)], market_open=False)

    assert (spy.approved_size, spy.stop_price) == (0, None)


def test_verdict_reads_as_text() -> None:
    targets = [
        target("SPY", "long", 0.10),
        target("NVDA", "short", 0.25),
        target("XLV", "flat", 0),
    ]

    text = verdict_text(targets, review(targets))

    spy, nvda, xlv = text.splitlines()
    assert spy == (
        "SPY: long 0.1000 accepted. invalidation 90.00 moved to 95.00: the max loss of"
        " 0.05."
    )
    assert nvda == (
        "NVDA: asked short 0.2500, approved short 0.1500. cut from 0.2500 to 0.1500: at"
        " most 0.15 per symbol; invalidation 110.00 moved to 105.00: the max loss of"
        " 0.05."
    )
    assert xlv == "XLV: flat accepted."
