# Evaluation

How do we know Kelly's decisions are sound? Not from its PnL: a few weeks of returns are
mostly noise. Each part of the decision is measured on its own, against a baseline, and
the results decide how Kelly uses it. The dashboard's
[Evaluation page](https://agentkelly.vercel.app/evaluation) shows the same numbers, live.

| Question | Method | Result | What it changed |
|---|---|---|---|
| Are Timestral's ranges right? | Backtest, live calibration | Yes in the backtest (82% inside the 80% range); narrower live so far | Stops and sizing are built on the ranges |
| Does its median beat a naive guess? | Backtest, MASE | No: it ties the random walk | Kelly does not trade the median alone |
| Does p_up have a direction? | Backtest, p_up per band | No: AUC 0.49 | The 0.55/0.45 threshold is a turnover filter, not an edge |
| Does the LLM make numbers up? | Rationale check | No: every cited number found | The LLM's text can be audited against its inputs |
| Do Kelly's picks add anything? | SPY at Kelly's own exposure | Too few days to say | Reported with that warning |
| Do news or earnings dates help? | Ablations with a placebo | No | Both stay out of the forecast ([experiments](experiments.md)) |

## Backtest: Timestral replayed on the past

`backend/src/kelly/evaluation/backtest.py` (D-028 in [decisions](decisions.md)).

At the cycle hours (10:00, 12:00, 15:00 New York) of the last 60 sessions, each symbol is
forecast exactly as live: the same 180 days of context, all before the origin, the same
covariates with their publication lags, the same 7-hour horizon. Each forecast is then
scored against the closes that followed. Run of 2026-12-11: 173 origins, 1,557 forecasts.

**Baselines.** The random walk ("the next price is the last one") is the honest bar for a
price forecast. The seasonal naive repeats the same hour of the previous session. For the
whole distribution, the empirical baseline takes the last close times the quantiles of the
symbol's past returns over the same context: the cheapest range Kelly could use instead.

**Metrics.**

- **CRPS** scores the whole distribution: each of the 21 quantiles pays when the outcome
  lands on its wrong side. It rewards a range that is narrow *and* right; for a point
  forecast it is the absolute error. It is the main score, because Kelly uses the range.
- **MASE** scores the median only: the absolute error over the symbol's typical one-hour
  move, so symbols compare. Read against the random walk's.
- **Coverage**: the share of outcomes inside the 80% range (q10 to q90). It should be 0.80.
- **p_up calibration**: in the risk engine's bands, how often the price really went up.

**Results.**

| | Timestral | Baseline |
|---|---|---|
| CRPS, all steps (bps of the price) | **65.8** | 66.4 (empirical) |
| Inside the 80% range | **0.82** | 0.76 (empirical, too narrow) |
| MASE, all steps | 2.50 | 2.48 (random walk) |

| p_up band | Forecasts | Mean p_up | Went up |
|---|---|---|---|
| long (≥ 0.55) | 256 | 0.58 | 47% |
| no edge | 1,163 | 0.50 | 48% |
| short (≤ 0.45) | 138 | 0.43 | 46% |

The ranges are calibrated and a little better than the empirical baseline; the median
ties the random walk, as expected for prices; **p_up has no direction** (AUC 0.49, every
band goes up about as often). The same run on 13 more symbols from other sectors gives the
same: it is not a tech effect. No other threshold does better.

**What it changed.** Kelly's measured strength is its ranges, so the risk engine builds on
them: each stop sits beyond the forecast's 80% range at the horizon, within a 5% loss
(D-025). The threshold that keeps Kelly out of near coin flips stays at 0.55, stated for
what it is: it limits turnover (spread and stops paid), it does not select winners (D-023).

**Limits.** Origins overlap (7-hour horizon, origins 2 or 3 hours apart) and the symbols
move together, so the effective sample is much smaller than 1,557; differences of a few
percent in CRPS are not proven.

## Live calibration: the forecasts Kelly actually saw

`backend/src/kelly/evaluation/calibration.py` (D-051).

The journal keeps each cycle's forecasts. Once their hours have closed, they are scored
like the backtest's: coverage of the 50%, 80% and 90% ranges, CRPS, and the median's error
next to the random walk's. This checks what Kelly traded on, with no replay to get wrong.

So far (6 cycles, 2026-12-09 to 12-11) the ranges are **narrower live than in the
backtest**: the 80% range held 73% of outcomes one hour ahead and fewer further out, in a
week when SPY fell 3%. The sample is small and its points overlap (a cycle's 7 hours, 12
correlated symbols): it is the number to watch as cycles accumulate.

## Rationale check: does the LLM make numbers up?

`backend/src/kelly/evaluation/rationale_check.py` (D-052).

Every decimal number in Kelly's rationales and theses is looked up in what it saw that
cycle: the system prompt, the cycle's prompt, every tool result and the risk engine's
verdicts. Integers, percentages and Kelly's own outputs (size, stop, target) are left out.
So far: **328 cited numbers, all found**. A number found nowhere would be either a
computation, to check by hand, or an invention.

## Return at Kelly's own exposure

`backend/src/kelly/evaluation/benchmark.py` (D-053, D-055).

A book 30% net long gains in a rising market without any skill. So between two cycles the
benchmark holds SPY at the net exposure Kelly actually held, cut at each stop that filled in
between. The gap is what Kelly's picks and sides added. So far: Kelly −0.57%, the benchmark
−0.35%, SPY held −3.08%. Over a few days this is noise, and the page says so. The page also
counts the stops hit against the positions opened (D-025 expects about 1 in 5 from noise).
Its count is high because of the first cycles: Alpaca's paper account filled most orders
only in part, so a close could leave shares behind under their stop, which later fired.
Since cycle 8, every trade is a DAY order that fills whole (D-057), and this no longer
happens.

## Run it

The backtest takes about 14 minutes of Timestral, too long for the API: `--json` freezes
its results in `backend/src/kelly/evaluation/backtest_results.json`, which the API serves.
To refresh it, run it, commit the file and merge.

```bash
cd backend
uv run python -m kelly.evaluation.backtest --json
```

The other three read the journal at `DATABASE_URL` and are computed on each call by the API:

```bash
cd backend
uv run python -m kelly.evaluation.calibration
uv run python -m kelly.evaluation.rationale_check
uv run python -m kelly.evaluation.benchmark
```

On the production journal, run them on the server, e.g.
`docker compose run --rm worker python -m kelly.evaluation.calibration`.
