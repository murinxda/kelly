from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from factories import decision
from sqlalchemy import Engine, inspect
from sqlalchemy.exc import IntegrityError, StatementError
from sqlmodel import Session

from kelly.journal.models import (
    Cycle,
    Decision,
    Fill,
    NewsScore,
    TradeOrder,
    UTCDateTime,
)
from kelly.journal.queries import (
    latest_cycle_id,
    latest_theses,
    load_cycle,
    make_engine,
    news_scores,
    recent_cycles,
    save_cycle,
    save_scores,
    scored_articles,
)
from kelly.journal.render import cycle_text


def test_creates_tables(engine: Engine) -> None:

    assert set(inspect(engine).get_table_names()) == {
        "cycle",
        "decision",
        "trade_order",
        "fill",
        "news_score",
    }


def spy_order() -> TradeOrder:
    return TradeOrder(
        client_order_id="kelly-1-SPY",
        symbol="SPY",
        side="buy",
        qty=3,
        limit_price=Decimal("680.5"),
        status="new",
    )


def test_client_order_id_is_unique(engine: Engine) -> None:

    cycle = Cycle(
        started_at=datetime(2026, 12, 7, 15, 20, tzinfo=UTC),
        status="running",
        orders=[spy_order(), spy_order()],
    )

    with Session(engine) as session:
        session.add(cycle)
        with pytest.raises(IntegrityError):
            session.commit()


def test_foreign_keys_are_checked(engine: Engine) -> None:
    # SQLite ignores them by default; Postgres would refuse an order of a missing cycle.
    order = spy_order()
    order.cycle_id = 42

    with Session(engine) as session:
        session.add(order)
        with pytest.raises(IntegrityError):
            session.commit()


def full_cycle() -> Cycle:
    paris = timezone(timedelta(hours=1))
    order = spy_order()
    order.fills = [
        Fill(
            filled_at=datetime(2026, 12, 7, 15, 30, 1, tzinfo=UTC),
            qty=2,
            price=Decimal("680.4033"),
        )
    ]
    return Cycle(
        started_at=datetime(2026, 12, 7, 16, 20, tzinfo=paris),
        finished_at=datetime(2026, 12, 7, 15, 21, tzinfo=UTC),
        status="done",
        inputs={"SPY": {"last_close": 680.1, "p_up": 0.58}},
        prompt="Decide the book.",
        llm_output={"SPY": {"direction": "long", "size": 0.08}},
        decisions=[
            Decision(
                symbol="SPY",
                direction="long",
                size=0.08,
                confidence=0.6,
                rationale="P(up) 0.58, range 1.2%",
                thesis="Uptrend into CPI.",
                invalidation=Decimal("672.5"),
                target=Decimal("688.0"),
                horizon_hours=7,
                approved_size=0.08,
            )
        ],
        orders=[order],
    )


def test_saves_and_loads_a_full_cycle(engine: Engine) -> None:

    cycle_id = save_cycle(engine, full_cycle())
    cycle = load_cycle(engine, cycle_id)

    # Dates come back in UTC, with their time zone, whatever zone they were written in.
    assert cycle.started_at == datetime(2026, 12, 7, 15, 20, tzinfo=UTC)
    assert cycle.started_at.tzinfo == UTC
    assert cycle.inputs == {"SPY": {"last_close": 680.1, "p_up": 0.58}}
    assert cycle.llm_output == {"SPY": {"direction": "long", "size": 0.08}}
    [decision] = cycle.decisions
    assert decision.rationale == "P(up) 0.58, range 1.2%"
    assert decision.invalidation == Decimal("672.5")
    assert decision.horizon_hours == 7
    [order] = cycle.orders
    assert order.client_order_id == "kelly-1-SPY"
    assert order.qty - sum(f.qty for f in order.fills) == 1  # unfilled quantity
    # Prices come back exact, sub-penny included.
    assert order.limit_price == Decimal("680.5")
    assert order.fills[0].price == Decimal("680.4033")
    assert order.fills[0].filled_at.tzinfo == UTC


def test_saved_cycle_stays_usable(engine: Engine) -> None:
    cycle = full_cycle()

    save_cycle(engine, cycle)

    assert cycle.decisions[0].symbol == "SPY"
    assert cycle.orders[0].fills[0].qty == 2


def test_dates_read_back_in_utc_from_postgres() -> None:
    # Postgres returns a date in the connection's time zone, e.g. Paris.
    paris = timezone(timedelta(hours=1))
    stored = datetime(2026, 12, 7, 16, 20, tzinfo=paris)

    value = UTCDateTime().process_result_value(stored, make_engine("sqlite://").dialect)

    assert value == stored
    assert value is not None and value.tzinfo == UTC


def test_unknown_cycle_fails(engine: Engine) -> None:

    with pytest.raises(LookupError):
        load_cycle(engine, 42)


def test_naive_datetime_is_refused(engine: Engine) -> None:
    cycle = Cycle(started_at=datetime(2026, 12, 7, 15, 20), status="running")

    with pytest.raises(StatementError):
        save_cycle(engine, cycle)


def cycle_at(hour: int, status: str, *decisions: Decision) -> Cycle:
    return Cycle(
        started_at=datetime(2026, 12, 8, hour, 20, tzinfo=UTC),
        status=status,
        decisions=list(decisions),
    )


def test_latest_theses(engine: Engine) -> None:
    save_cycle(
        engine,
        cycle_at(
            16,
            "done",
            decision("SPY", "long", "SPY newer"),
            decision("XLE", "short", "XLE thesis"),
            decision("NVDA", "flat"),  # closed: no thesis any more
        ),
    )
    # Saved after but earlier in time: the date, not the insertion order, decides.
    save_cycle(engine, cycle_at(15, "done", decision("SPY", "long", "SPY older")))
    # A cycle that failed before any order: its decisions do not replace the theses.
    save_cycle(engine, cycle_at(19, "failed", decision("XLE", "long", "never traded")))

    theses = latest_theses(engine)

    assert {s: d.thesis for s, d in theses.items()} == {
        "SPY": "SPY newer",
        "XLE": "XLE thesis",
    }


def test_no_theses_before_the_first_cycle(engine: Engine) -> None:
    assert latest_theses(engine) == {}


def test_recent_cycles(engine: Engine) -> None:
    for hour in (15, 16, 17):
        save_cycle(engine, cycle_at(hour, "done", decision("SPY", "flat")))
    save_cycle(engine, cycle_at(18, "failed"))
    # Its orders went out before it failed: the positions follow its decisions.
    save_cycle(engine, cycle_at(19, "failed_after_orders", decision("SPY", "flat")))

    cycles = recent_cycles(engine, 2)

    assert [c.started_at.hour for c in cycles] == [19, 17]
    assert cycles[0].decisions[0].symbol == "SPY"  # loaded with the cycle


def test_deadline_is_saved_with_the_decision(engine: Engine) -> None:
    spy = decision("SPY", "long", "thesis")
    spy.expires_at = datetime(2026, 12, 9, 12, tzinfo=UTC)
    cycle_id = save_cycle(engine, cycle_at(15, "done", spy))

    assert load_cycle(engine, cycle_id).decisions[0].expires_at == spy.expires_at


def test_cycle_text_shows_the_whole_cycle(engine: Engine) -> None:
    cycle = full_cycle()
    # Inputs and LLM output in the shapes run_cycle writes them.
    cycle.inputs = {
        "signals": {
            "SPY": {
                "price": 680.1,
                "p_up": 0.58,
                "median_return": 0.004,
                "range_width": 0.012,
            }
        },
        "positions": [{"symbol": "XLE", "qty": -51, "market_value": -3204.1}],
        "equity": 100_000.0,
        "market_open": True,
        "expired": [],
    }
    cycle.llm_output = {
        "submissions": [
            {
                "verdicts": [
                    {
                        "symbol": "SPY",
                        "direction": "long",
                        "size": 0.08,
                        "approved_size": 0.08,
                        "notes": ["stop at the agent's invalidation 672.5"],
                    }
                ]
            }
        ]
    }
    cycle.decisions[0].risk_note = "stop at the agent's invalidation 672.5"

    text = cycle_text(load_cycle(engine, save_cycle(engine, cycle)))

    for line in [
        "Cycle 1: done, started 2026-12-07 15:20:00 UTC, 60 s",
        "== Inputs: equity 100000.00, market open, expired: none",
        "  position XLE -51 shares, -3204.10",
        "  SPY       680.10  0.580   +0.40%   1.20%",
        "Decide the book.",
        "  SPY   long    8.0% -> long    8.0%  stop at the agent's invalidation 672.5",
        "        thesis: Uptrend into CPI.",
        "        notes: stop at the agent's invalidation 672.5",
        "  kelly-1-SPY: buy 3 SPY, limit 680.5000, new",
        "        filled 2 at 680.4033, 15:30:01 UTC",
    ]:
        assert line in text.splitlines(), line


def test_cycle_text_of_a_cycle_that_failed_at_once() -> None:
    failed = Cycle(
        id=3,
        started_at=datetime(2026, 12, 8, 15, 20, tzinfo=UTC),
        status="failed",
        error="RuntimeError: Alpaca is down",
    )

    assert cycle_text(failed) == (
        "Cycle 3: failed, started 2026-12-08 15:20:00 UTC\n"
        "Error: RuntimeError: Alpaca is down"
    )


def test_latest_cycle_is_the_last_started(engine: Engine) -> None:
    with pytest.raises(LookupError):
        latest_cycle_id(engine)

    save_cycle(engine, cycle_at(15, "done"))
    last = save_cycle(engine, cycle_at(16, "failed"))

    assert latest_cycle_id(engine) == last


def test_inputs_read_through_the_model_older_cycles_included() -> None:
    # A cycle from before book_read_at and the forecasts (D-046, D-055) still reads.
    old = Cycle(
        started_at=datetime(2026, 12, 7, 15, 20, tzinfo=UTC),
        status="done",
        inputs={
            "signals": {"SPY": {"price": 680.1, "p_up": 0.58}},
            "positions": [{"symbol": "XLE", "qty": -51, "market_value": -3204.1}],
            "equity": 100_000.0,
        },
    )
    inputs = old.read_inputs()
    assert inputs.signals["SPY"].p_up == 0.58
    assert inputs.positions is not None and inputs.positions[0].market_value == -3204.1
    assert (inputs.book_read_at, inputs.forecasts, inputs.expired) == (None, {}, [])
    # A cycle that recorded nothing: no book, not an empty one.
    assert (
        Cycle(started_at=old.started_at, status="failed").read_inputs().positions
        is None
    )


def score(article_id: int, symbol: str, hour: int, version: str = "v1") -> NewsScore:
    return NewsScore(
        article_id=article_id,
        symbol=symbol,
        prompt_version=version,
        published=datetime(2026, 12, 9, hour, tzinfo=UTC),
        headline=f"headline {article_id}",
        sentiment=-0.5,
        relevance=0.9,
        model="mistral-small",
    )


def test_scored_articles_per_prompt_version(engine: Engine) -> None:
    save_scores(
        engine, [score(1, "NVDA", 13), score(1, "AAPL", 13), score(2, "NVDA", 9)]
    )
    save_scores(engine, [score(1, "NVDA", 13, version="v2")])

    assert scored_articles(engine, "v1") == {(1, "NVDA"), (1, "AAPL"), (2, "NVDA")}
    assert scored_articles(engine, "v2") == {(1, "NVDA")}
    assert scored_articles(engine, "v3") == set()


def test_news_scores_in_window_oldest_first(engine: Engine) -> None:
    save_scores(
        engine,
        [
            score(3, "NVDA", 15),
            score(1, "NVDA", 13),
            score(2, "AAPL", 13),
            score(4, "MSFT", 9),
        ],
    )
    save_scores(engine, [score(5, "NVDA", 14, version="v2")])

    scores = news_scores(
        engine,
        "v1",
        datetime(2026, 12, 9, 10, tzinfo=UTC),
        datetime(2026, 12, 9, 15, tzinfo=UTC),  # excluded: the 15:00 article is out
    )

    assert [(s.article_id, s.symbol) for s in scores] == [(2, "AAPL"), (1, "NVDA")]
    assert scores[0].published == datetime(2026, 12, 9, 13, tzinfo=UTC)
    assert (scores[0].sentiment, scores[0].relevance) == (-0.5, 0.9)


def test_an_article_is_scored_once_per_version(engine: Engine) -> None:
    save_scores(engine, [score(1, "NVDA", 13)])

    with pytest.raises(IntegrityError):
        save_scores(engine, [score(1, "NVDA", 13)])
