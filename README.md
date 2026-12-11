# Kelly

Kelly is an autonomous paper-trading agent. It trades a small long/short book on an
[Alpaca](https://alpaca.markets) paper account, deciding its positions with a Mistral LLM
helped by forecasts from [Timestral](https://mistral.ai/news/timestral/), Mistral's time-series
foundation model.

**Dashboard (read-only): <https://agentkelly.vercel.app>.** Its pages show the account and
Kelly's book (home, Positions), every cycle with what Kelly saw, decided and sent
(Cycles), and whether its decisions are sound (Evaluation).

- [`PLAN.md`](PLAN.md): architecture and build steps.
- [`decisions.md`](decisions.md): why it is built this way (`D-0xx` below points there).

## How it works

Three times per trading day (10:20, 12:20 and 15:20 New York time), the worker runs a
**cycle**:

1. **Forecast:** Timestral forecasts the next 7 session hours of each symbol of the
   universe (6 ETFs and 6 stocks), as quantiles; the code turns them into signals (median
   price, probability of a rise, range).
2. **Decide:** Mistral Large 4 reads the signals, the positions and its earlier theses, may
   call tools (a symbol's full forecast, its recent decisions), and submits target
   positions with a rationale and, for a new position, the price that would prove it
   wrong (its invalidation).
3. **Check:** a risk engine in plain code (no LLM) caps sizes and exposure, and sets each
   new position's stop level: Kelly's invalidation, moved if needed to lie beyond the
   forecast's noise and within a 5% loss (or the position is refused). It sends its
   verdict back, and Kelly may revise twice.
4. **Trade:** the approved targets become orders on the Alpaca paper account. After each
   trade the code places a trailing stop at Alpaca: it starts at the level the risk engine
   set, follows the price, and protects the position between cycles.
5. **Journal:** everything (inputs, the LLM conversation, decisions, orders, fills, errors)
   goes into Postgres, which the API serves to the dashboard.

## Repository layout

| Folder | Content |
|---|---|
| `backend/` | Python (FastAPI): the agent, its API |
| `frontend/` | Next.js: the read-only dashboard |

## Prerequisites

- [uv](https://docs.astral.sh/uv/) (installs Python 3.12 for you)
- Node.js 22 and npm
- Two API keys, in `backend/.env` (from `backend/.env.example`):
  - **Alpaca paper trading** (`ALPACA_API_KEY`, `ALPACA_SECRET_KEY`): a free account at
    [alpaca.markets](https://app.alpaca.markets), then Paper, API keys. The free market
    data plan is enough (D-015).
  - **Mistral** (`MISTRAL_API_KEY`): from [Mistral AI Studio](https://console.mistral.ai/api-keys),
    with access to Mistral Large 4.

Timestral's weights download without a key. Production needs more (a Postgres URL, the
dashboard's token): see [Production](#production).

## Backend

### Run locally

```bash
cd backend
uv sync                                    # install Python 3.12 and the dependencies
cp .env.example .env                       # then fill in your Alpaca paper and Mistral keys
uv run python -m kelly.worker --dry-run    # start Kelly; drop --dry-run to send paper orders

# Only for the dashboard (see Frontend), in another terminal from backend/:
uv run uvicorn kelly.api.app:app --reload  # the API, http://localhost:8000/health
```

The worker runs a cycle at 10:20, 12:20 and 15:20 New York time on each trading day
(forecast, decision, orders, journal) and runs until stopped (Ctrl-C). It logs each step,
a summary of each cycle (decisions, approved sizes, notes, orders) and when the next one is
due. The first cycle downloads the Timestral-209M weights (about 840 MB, to the Hugging
Face cache); the model needs about 1.5 GB of RAM. The journal is a local SQLite file,
`backend/kelly.db`, unless `DATABASE_URL` says otherwise.

A failed call to Mistral (rate limit, server error, lost connection) is tried again for up
to 2 minutes; a cycle that still fails before sending any order runs again once, 5 minutes
later, if the market stays open 30 minutes more (D-056). Failures are logged as errors and
show as failed cycles on the dashboard; there is no alert (D-056 says how to add one).

### Available commands

Optional, to check the set-up or look inside Kelly. Run them from `backend/` with
`uv run python -m <module>`:

| Module | What it does |
|---|---|
| `kelly.execution.broker` | Checks the Alpaca connection: prints the paper account and its open positions. |
| `kelly.forecast.pipeline` | Forecasts the whole universe with Timestral and prints the signals. |
| `kelly.agent.llm` | Asks Kelly for one decision (forecasts, account, Mistral Large 4) and prints the prompt, the targets and the risk engine's verdict on each submission. Sends no order. |
| `kelly.worker --once --dry-run` | Runs one full cycle now, journals it and stops, without sending orders. Outside market hours (9:30 to 16:00 New York) it decides but plans no order. **Without `--dry-run`, `--once` sends real orders on the paper account.** |
| `kelly.journal [cycle_id]` | Prints a cycle from the journal (inputs, prompt, submissions and verdicts, decisions, orders and fills); without an id, the last one. |

The evaluation scripts are listed under [Evaluation](#evaluation).

### Docker

Run the backend in Docker (the image does not hold the Timestral weights: the `kelly-hf`
volume keeps them after the first download, see `decisions.md`, D-029):

```bash
cd backend
docker build -t kelly-backend .
docker run --rm -p 8000:8000 --env-file .env -v kelly-hf:/data/huggingface kelly-backend
```

The same image runs the modules above, for example
`docker run --rm --env-file .env -v kelly-hf:/data/huggingface kelly-backend python -m kelly.forecast.pipeline`.

### Production

Any machine that runs Docker Compose will do, with **4 GB of RAM** (a cycle peaks at
2.0 GB) and IPv4 (the image build clones Timestral from GitHub), plus a **Postgres**
database for the journal: Kelly creates its tables on the first cycle. This one runs on a
small VM with a managed Postgres next to it (D-041, D-042).

Compose runs the API and the worker from the image above, restarted if they stop, and
[Caddy](https://caddyserver.com) in front of the API for HTTPS. On the server,
`backend/.env` holds:

- the **production** Alpaca paper keys (D-030) and the Mistral key;
- `DATABASE_URL`, the Postgres URL with the psycopg driver (`postgresql+psycopg://...`):
  Compose refuses to start without it;
- for the dashboard (D-049): `KELLY_API_TOKEN`, a long random string
  (`openssl rand -hex 32`) the dashboard must send, and `KELLY_API_HOST`, the API's public
  name, for which Caddy gets a certificate on the first start (without a domain of your
  own, the server's IP with dashes and `.sslip.io`).

Open only HTTPS (443) and SSH to the internet: the API's port is not published, only Caddy
reaches it. Then, from `backend/`, check before trading:

```bash
docker compose run --rm worker python -m kelly.execution.broker    # must show the production account
docker compose run --rm worker python -m kelly.worker --once --dry-run   # creates the tables, downloads the weights
```

When all is ready, start Kelly (the worker), the API for the dashboard and Caddy, in the
background; the same command updates them after a `git pull`:

```bash
docker compose up -d --build
curl https://<KELLY_API_HOST>/health   # answers {"status":"ok"}
```

Then, to follow or stop it:

```bash
docker compose logs -f worker    # the cycles and their summaries
docker compose run --rm worker python -m kelly.journal   # the last cycle
docker compose down              # stop everything
```

### Automatic deploys

This repository deploys on every merge to `main`: once CI passes, a GitHub Actions
workflow (`.github/workflows/deploy.yml`) runs `backend/deploy.sh` on the server over SSH.
The script builds the new image, waits for a running cycle to end, then restarts the
containers. D-043 explains it and lists the secrets it needs. Any other way to deploy
works as long as it does not restart the worker during a cycle.

### Checks

The tests need no key and no network. CI runs these checks, and the frontend's, on every
pull request and on `main`:

```bash
cd backend
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy src tests scripts
```

## Evaluation

Are Kelly's decisions sound? Four scripts, run by hand from `backend/`; the dashboard's
Evaluation page (`/evaluation` in the API) shows the same numbers. Whether news improve
the forecasts, or earnings dates, is tested in [Experiments](#experiments).

The **backtest** replays Timestral at the cycle hours of the last 60 sessions and scores
it against naive baselines (D-028). It takes about 14 minutes of Timestral, too long for
the API, so it is frozen: `--json` writes its results to
`backend/src/kelly/evaluation/backtest_results.json`, which goes into the image and is
served by `/evaluation`. To refresh it (before a demo, say): run it locally, commit the file, merge.

```bash
cd backend
uv run python -m kelly.evaluation.backtest --json
```

The other three read the journal at `DATABASE_URL`, so they are computed on each call by
the API too: the live forecasts against the closes that followed (D-051), the numbers
Kelly cites looked up in what it saw (D-052), and Kelly's return against SPY held at its
own net exposure (D-053).

```bash
cd backend
uv run python -m kelly.evaluation.calibration
uv run python -m kelly.evaluation.rationale_check
uv run python -m kelly.evaluation.benchmark
```

On the production journal, run them on the server, e.g.
`docker compose run --rm worker python -m kelly.evaluation.calibration`.

## Experiments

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

### News: do they make the forecasts better?

**How it works** (`experiments/news/`; `decisions.md`, D-002, D-058, D-059):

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

**Reproduce it locally.** It needs the backend set up as in [Run locally](#run-locally):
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

### Earnings dates: does Timestral see them coming?

Earnings move a stock more than any other scheduled event, and their dates are known
ahead, like FOMC and CPI days, which Timestral already gets as known-future flags.

**How it works** (`experiments/earnings/`; `decisions.md`, D-060, D-061):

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
the upcoming dates, which the SEC does not have, and is left for later (`PLAN.md`).

## Frontend

### Run locally

```bash
cd frontend
npm install
npm run dev   # http://localhost:3000
```

The dashboard reads Kelly's API on the server, never from the browser. `KELLY_API_URL` sets
where it is (default `http://localhost:8000`: run the backend's `uvicorn` alongside). Pages
are cached and refreshed every minute; without an API they show it as unavailable.

### Deploy

Any host for Next.js will do. The dashboard needs two environment variables, read on the
server only (no `NEXT_PUBLIC_` prefix): `KELLY_API_URL`, the API's address
(`https://` and `KELLY_API_HOST`), and `KELLY_API_TOKEN`, the same token as the backend's.
This one runs on Vercel, from the `frontend` folder, and deploys on every push to `main`
(D-049).

### API types

The API's types are generated from the backend's OpenAPI schema, so the pydantic models
stay the one definition. After changing a model the API returns, regenerate them (needs
`uv`, as for the backend); CI fails if the committed types are out of date:

```bash
cd frontend
npm run api-types   # writes src/lib/api-types.ts
```

### Checks

```bash
cd frontend
npm run lint
npm test        # Node's own test runner, no browser
npm run build
```
