# Experiments

An idea that could improve the forecasts is measured before Kelly uses it. Each
experiment runs the backtest with and without the idea, plus a **placebo**: the same
input at the wrong time. Adding any column moves Timestral's quantiles a little, so a
gain the placebo also gets is not the idea's. Scores are paired by forecast, with a 95%
interval from a bootstrap by day. **The rule to adopt the idea is committed before the
first run**, so the result cannot bend it.

The code lives in `backend/src/kelly/experiments/`, apart from the code Kelly runs: no
module outside it imports it (a test checks), and its tables are not created in the
journal (D-062). The backtest only offers generic hooks for it, off by default.

| Experiment | Question | Verdict |
|---|---|---|
| [News](#news-do-they-make-the-forecasts-better) | Do news scored by Mistral Small 4 make Timestral's forecasts better? | No: the placebo gains as much |
| [Earnings dates](#earnings-dates-does-timestral-see-them-coming) | Does a flag on each stock's earnings sessions help Timestral where it errs most? | No: no gain near earnings |

Neither is used live.

## News: do they make the forecasts better?

**How it works** (`experiments/news/`; [decisions](decisions.md), D-002, D-058, D-059):

1. **Fetch:** Alpaca's news API (`fetch.py`). It tags articles with the 6 stocks, 2 to 4
   a session each, and none with the ETFs. The feed starts on 2026-04-29.
2. **Score:** Mistral Small 4 scores each article for its stock: sentiment from -1 to 1,
   relevance from 0 to 1, as structured output, with no date in the prompt
   (`scores.py`, D-002). Scores are kept in their own table (`news_score`, `store.py`), so
   each article is scored once.
3. **Covariates:** per hourly bar, the sentiment against the stock's own earlier mean
   (the scores lean positive), times relevance, and log(1 + articles); both halve every
   session. An article counts from the first bar that closes after it
   (`covariates.py`, D-058).
4. **Ablation:** the backtest on the 6 stocks, run with and without the news, and with a
   placebo (the same news six weeks late). Scores are paired by origin, and the
   difference gets a 95% interval from a bootstrap by day. **The rule to adopt news was
   committed before the first run** (D-059): CRPS better beyond noise, coverage within
   0.02, and no gain from the placebo. A fourth variant, the news at random times, is a
   diagnostic outside the rule (`ablation.py`).

**Reproduce it locally.** It needs the backend set up as in [Quickstart](../README.md#quickstart):
Alpaca and Mistral keys in `backend/.env`, and the Timestral weights. The scores go to
the database at `DATABASE_URL` (the local SQLite file by default; keep it local).

```bash
cd backend
uv run python -m kelly.experiments.news.coverage       # articles per symbol, seconds
uv run python -m kelly.experiments.news.scores 270     # ~3,400 articles, ~26 min, a few cents
uv run python -m kelly.experiments.news.ablation --csv news_ablation.csv   # ~40 min
```

Scoring skips the articles already scored, so it can be stopped and run again. The
ablation covers the last 60 sessions: run on another day, its numbers will differ. It
prints each variant's scores, the busiest quarter of origins, and the rule's verdict.

**Conclusion** (run of 2026-12-11, 1,038 forecasts per variant):

| | CRPS (bps) | Against the base | 95% interval |
|---|---|---|---|
| Base, no news | 75.00 | | |
| News | 74.68 | -0.32 | [-0.66, -0.04] |
| Placebo, six weeks late | 74.56 | -0.44 | [-1.07, -0.02] |
| Noise, random times | 74.69 | -0.31 | [-0.82, +0.08] |

The news improve CRPS a little, but news six weeks late, or at random times, improve it
as much. The gain is Timestral's response to one more covariate of that shape, not
information in the news. The rule says no: **the news stay out of the forecast**.
Coverage holds (0.83), and p_up still has no direction with news (AUC 0.51).

## Earnings dates: does Timestral see them coming?

Earnings move a stock more than any other scheduled event, and their dates are known
ahead, like FOMC and CPI days, which Timestral already gets as known-future flags.

**How it works** (`experiments/earnings/`; [decisions](decisions.md), D-060, D-061):

1. **Dates:** each 8-K with item 2.02 ("Results of Operations") the 6 stocks filed at
   the SEC since January 2025 (`sec.py`). Its acceptance time, in UTC, says whether the
   results came before the open (JPM, LLY, WMT, about 7:00 New York) or after the close
   (AAPL, MSFT, NVDA, 16:05 to 16:30). The list keeps the **session the price reacts
   in**: that day, or the next one. 49 sessions, kept by hand in `dates.py`.
2. **Flag:** `earnings_day`, 1 on the bars of a reaction session, as a known-future
   covariate; the ETFs get no column.
3. **Ablation:** the backtest on the 6 stocks over 250 sessions (about 24 releases), one
   origin a day at 15:00 New York: its 7 bars ahead cross the night into the next
   session, where most reactions land. Three runs: base, flag, and a placebo flag two
   weeks late. **The rule** (D-061): the flag must improve CRPS on the forecasts that
   reach a reaction session, not harm the others, and the placebo must not gain
   (`ablation.py`).

**Reproduce it locally.** The dates are already in `dates.py`; the SEC script is only
needed to extend them (the next releases come from mid-January 2027). The SEC asks every
automated client for a contact address: set it yourself.

```bash
cd backend
export SEC_USER_AGENT="Your Name your.address@example.com"
uv run python -m kelly.experiments.earnings.sec                    # prints the dates, seconds
uv run python -m kelly.experiments.earnings.ablation --csv earnings_ablation.csv   # ~40 min
```

**Conclusion** (run of 2026-12-11, 1,476 forecasts over 246 days, 48 near earnings,
24 releases):

| CRPS (bps) | Base | Flag | Flag against the base | 95% interval |
|---|---|---|---|---|
| Near earnings | 246.1 | 245.3 | -0.8 | [-25.3, +19.5] |
| All forecasts | 86.9 | 87.4 | +0.5 | [-0.4, +1.4] |

The placebo near earnings: +0.05 [-0.37, +0.60]. The flag does not improve the forecasts
near earnings, so the rule says no: **the flag stays out of the forecast**.

What it shows matters more than the flag. Near earnings, Timestral's error is **three
times its usual**, and its 80% range holds the price only **half the time** (coverage
0.49; 0.53 with the flag). With about two releases in its 180-day context, Timestral
cannot learn what the flag means. The dates would serve better in the risk engine, as a
plain rule (no new position just before a stock's results, or a smaller one); that needs
the upcoming dates, which the SEC does not have, and is left for later ([plan](plan.md)).
