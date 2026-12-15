# Kelly — project plan

> **Kelly** is both the project and the agent's name (see `decisions.md`, D-010).
> Started: Monday 2026-12-07. This file is the build plan, kept as a record: each big step
> was a branch and a pull request, each ticked item a commit.

## Goals

Kelly trades a small long/short book on an Alpaca paper account on its own. An LLM decides
the positions, helped by forecasts from **Timestral** (Mistral's time-series foundation
model); news analysis may add covariates for Timestral.

What matters is not the PnL of a few weeks, but:

1. how Timestral is integrated alongside the LLM,
2. how the autonomous agent is designed and deployed,
3. **how we know its decisions are sound.**

The agent had to **trade live as early as possible**: every day without trading is lost
track record. That drives the order of the steps below.

## Architecture

Each trading cycle is a fixed pipeline. The LLM acts only at the decision step.

```
Scheduler ─► Data ─► Timestral ─► News (bonus) ─► LLM decision ─► Risk engine ─► Alpaca ─► Journal
```

### Universe and cadence

- 12 liquid US ETFs and large caps: SPY, QQQ, XLK, XLF, XLE, XLV, AAPL, MSFT, NVDA, and
  JPM, LLY, WMT outside tech (D-063). All must be easy to borrow, so they can be shorted. No crypto (Alpaca cannot short it).
- Hourly bars. The agent decides about 3 times per trading day (after the open, midday, before
  the close), so about 15–20 real decisions a week.

### Data

- Prices and volume: Alpaca market data, SIP feed (all US exchanges, free with a 15-minute
  delay). Live price at execution: IEX real-time quote (free).
- Past covariates: VIX and Treasury yields from FRED (D-017). SPY as a market factor is not
  used yet.
- Known-future covariates: calendar features (day of week, hour) and scheduled-event flags
  (FOMC, CPI, earnings dates).

### Timestral

- Timestral-209M, run locally on CPU (`timestral` package, weights from Hugging Face).
- Per symbol, a forecast of the hourly close price (D-019) with the covariates above. Volume
  is fetched with the bars but not used yet.
- Signals derived from the 21 quantiles: median return, P(up), and the width of the
  forecast range (uncertainty).

### LLM decision

- Mistral Large 4, through the official `mistralai` SDK: chat completions, function calling and
  structured outputs, in our own thin loop.
- The prompt carries what every cycle needs, in two sections: its positions, each with its
  thesis, then the new opportunities (signals of the symbols with an edge it does not hold),
  plus equity. Tools to dig deeper: a symbol's full forecast, news, recent decisions, its
  recent end-of-day reflections. It ends by calling `submit_targets`,
  which returns the risk engine's verdict; it may revise at most twice (D-022). It has no
  order tool: execution stays in code.
- Output per symbol: a **target position**: **direction** (long / short / flat), **size**
  (% of equity), **confidence**, and a **rationale that cites the input numbers**. Closing a
  position is a flat target; orders are the gap between targets and current positions.
- For each position it holds: a **thesis**, an **invalidation level** (becomes the stop), a
  **target** and a **horizon**. Each cycle it reviews open positions against their thesis:
  hold, adjust or close (D-021).

### Risk engine (plain code, no LLM)

The LLM proposes, the code decides. Every change it makes is logged.

Long/short book, cash-collateralised (margin used only to allow shorts, never for leverage):

| Rule | Limit |
|---|---|
| Position per symbol | between −15% and +15% of equity |
| Gross exposure (sum of absolute positions) | ≤ 100% of equity |
| Net exposure (longs − shorts) | between −50% and +50% of equity |
| Shorts | easy-to-borrow symbols only, whole shares only |
| Stop per position | trailing stop resting at Alpaca (GTC), so it works between cycles and locks in profits (D-021, D-025) |
| Max loss per position | the initial stop is at most 5% from the entry price, and beyond the forecast's noise; a position whose noise is wider is not opened (D-025) |
| Market hours | no change while the market is closed (Alpaca's clock) |
| Minimum trade | a change below 2% of equity is skipped, except a close; no turnover cap (D-026) |

### Execution

- Alpaca paper account (margin, $100k, shorting enabled). The pattern-day-trader rule ended
  on 2026-06-04; FINRA's intraday margin rule that replaced it does not bind a book with no
  leverage (D-024).
- Orders computed from the gap between current and target positions, with an idempotent
  `client_order_id` so a retried cycle never doubles an order.
- IOC limit orders capped by the live IEX quote: buy at ask + buffer, sell at bid − buffer.
  They fill at the best market price (NBBO); what cannot fill at once is cancelled, never
  chased, and the next cycle reconciles from the actual positions (`decisions.md`, D-016).

### Journal

Every cycle is saved in full: input snapshot, forecasts, prompt, LLM output, risk-engine
changes, orders, fills and unfilled quantities. Any decision can be audited and replayed.

### News covariates (bonus)

- Source: Alpaca news API: articles for the 6 stocks, none for the ETFs (step 13, D-063).
- Mistral Small 4 extracts per-symbol sentiment and events (structured output).
- Sentiment becomes a **past** covariate. Scheduled events found in the news (earnings,
  guidance dates) become **known-future** covariates.

## How we show decisions are sound

What was built and what its results are: [`evaluation.md`](evaluation.md) and
[`experiments.md`](experiments.md). Planned at the start:

- [x] **Forecast quality**: rolling backtest of Timestral against naive baselines (random
  walk, seasonal naive, empirical): CRPS, MASE, and quantile coverage. Tracked live too.
- [x] **Faithful rationales**: every number the LLM cites is looked up in its inputs.
- [x] **Return at Kelly's own risk**: against SPY held at Kelly's net exposure.
- [x] **Ablations of inputs** (news, earnings dates), each with a placebo and a rule set
  before the run.
- [ ] **Strategy ablations**: replay past weeks with the full agent, a Timestral-only rule
  (no LLM), the LLM without Timestral and buy-and-hold, tickers hidden so the LLM cannot
  use what it remembers. Not built: the next step to say what the LLM adds.
- [ ] **Self-consistency**: sample several decisions on the same inputs, measure agreement.

## Tech stack

| Layer | Choice |
|---|---|
| Backend | Python 3.12, uv, FastAPI, Pydantic v2, SQLModel |
| Agent loop | `mistralai` SDK, own thin loop |
| Models | Timestral-209M (local), Mistral Large 4 (decisions), Mistral Small 4 (news) |
| Market | `alpaca-py`, FRED, GDELT |
| Scheduling | APScheduler, in a separate worker process |
| Storage | Postgres (SQLite for local dev) |
| Frontend | Next.js (App Router), TypeScript, Tailwind, shadcn/ui, Recharts |
| Ops | Docker Compose on a small VM, frontend on Vercel, GitHub Actions CI, ruff, mypy, pytest |

### Dashboard (the read-only view of the paper account)

- Equity against SPY, gross and net exposure over time.
- Open positions (long and short).
- Timeline of decisions, with a drill-down per cycle: forecast fan charts, news, rationale,
  risk-engine changes, orders.
- Calibration page (forecast coverage, live and backtest).

## Steps

Each big step is a branch (and a pull request); each small step is a commit of at most 5 files,
changing as few lines as possible. Tick a small step when its commit is done.

Steps 1–9 get Kelly trading live: do them first, as fast as possible. The rest builds on live
trading.

### 1. `skeleton` — repository setup
- [x] Initial skeleton: FastAPI app with a `/health` route, Next.js app, `.gitignore`, README
      (allowed exception to the 5-file rule)
- [x] Settings module (Alpaca, Mistral, database) read from the environment, with a test, and
      `.env.example`
- [x] CI: GitHub Actions running ruff, mypy and pytest for the backend, lint and build for the
      frontend

### 2. `market-data` — data in
- [x] Alpaca client: read the account and open positions
- [x] Universe definition and hourly bars loader
- [x] Bars from the SIP feed (all exchanges, 15-minute delay), complete bars only
- [x] Live latest quote per symbol (IEX real-time, for execution)
- [x] FRED loader for past covariates (VIX, rates)
- [x] Known-future covariates: calendar features and scheduled-event flags
- [x] Bars kept only at the market calendar's session hours (early closes drop after-hours
      bars); account and positions fail loud on missing or unexpected data
- [x] Known-future flags for early-close days and days before a market holiday; record the
      FRED and event-list choices in `decisions.md`

### 3. `timestral-forecast` — forecasts
- [x] Forecaster wrapper: load Timestral, forecast one symbol, return the quantiles
- [x] Feed past and known-future covariates into the forecast
- [x] Signals from quantiles: median return, P(up), range width
- [x] Command that prints forecasts and signals for the whole universe
- [x] Hour and weekday passed as numbers, not categories (D-019: with prices as the target,
      Timestral's category encoding erases the intraday pattern)
- [x] Treasury yields lagged two trading days: FRED publishes them a day later than VIX
- [x] Docs match the code (PLAN data and Timestral sections, D-015, RAM in the README);
      the pipeline uses New York's date

### 4. `journal` — storage for every cycle
- [x] Database setup and tables for cycles, decisions, orders, fills
- [x] Write and read a full cycle record
- [x] Fixes from review: dates read back in UTC on Postgres too, a saved cycle stays usable,
      foreign keys checked on SQLite as on Postgres
- [x] Prices as `Numeric` (4 decimals, exact), quantities in whole shares; the `order` table
      becomes `trade_order` (`order` is an SQL keyword)
- [x] D-016 and D-021 reconciled: GTC stops are the one order resting between cycles; Alpaca
      constraints for step 7

### 5. `llm-decision` — Kelly decides
- [x] Decision schema: per symbol direction, size, confidence, rationale, thesis,
      invalidation level, target, horizon (and the matching journal fields)
- [x] Prompt and one structured call to Mistral Large 4 (tested with a mocked client)
- [x] Journal queries: the latest thesis per symbol, the decisions of the last cycles
- [x] The pipeline keeps each symbol's full forecast (quantiles per hour) with its signals
- [x] Tools (a symbol's full forecast, each position's thesis, recent decisions) and the
      function-calling loop, with a maximum number of rounds; signals, positions and equity
      stay in the prompt
- [x] Edge threshold in the prompt: no long or short on a near-coin-flip forecast (the first
      real call traded p_up 0.53)
- [x] Threshold enforced in code: the LLM is shown only the symbols with an edge and those
      held; the code sets the others flat (D-023)
- [x] Two sections in the prompt: "your positions" (each with its thesis, invalidation,
      target, horizon and current p_up, written in by the code: keep, reduce or close, judged
      on the thesis) and "new opportunities" (symbols with an edge not held: open only
      outside the band). One call and one book; the `get_positions` tool is removed: the prompt
      has it all
- [x] Fix seen in the journal's conversations: the first submission was refused in most
      cycles, flat targets carrying "null" as text or a thesis; a flat's thesis, levels and
      horizon are now dropped, not refused (D-048)

### 6. `risk-engine` — the code decides
- [x] Limits per position, gross exposure and net exposure
- [x] Market clock from Alpaca: is the market open now
- [x] Market hours (no change while closed) and minimum trade size (0.02 of equity, closes
      excepted; no turnover cap, D-026)
- [x] Initial stop: beyond the forecast's 80% range (noise), at most 5% from the entry price
      (max loss per position); a position whose noise is wider than that is refused (D-025;
      the first real call put stops at 0.3% against a 6% range). A pure function for now:
      `submit_targets` applies it to every opening
- [x] Trailing stops: a native `trailing_stop` order (GTC) at Alpaca for every position,
      trailing by the initial stop distance; moved or cancelled when the position changes
      (`stops.py`: what to do before and after a trade; execution sends it in step 7)
- [x] Direction check: opening or adding to a long needs p_up ≥ 0.55, to a short p_up ≤ 0.45,
      flips included (filtering the prompt cannot stop a short on p_up 0.58, D-023)
- [x] Horizon expiry in the risk engine: past its deadline (its horizon in session hours
      from the opening), a position must re-qualify as if new: kept only with an edge on
      its side, closed otherwise (a mechanical exit, like the stop, not left to the LLM;
      D-027)
- [x] Deadline per position: stored with each decision (set at an opening, a flip or a
      re-qualification, carried while the position is kept) and shown to the agent in the
      prompt; the expired symbols go to the risk engine
- [x] `review_book`: one call from the targets to the verdict. Initial stops on openings and
      flips (a refused one goes to 0 before the limits, freeing room for the others), then
      the limits; each verdict carries its stop price, and the whole verdict reads as text
      for the agent
- [x] `submit_targets` tool: the agent ends by submitting its targets and gets the verdict
      back; it may revise at most twice, the risk engine's version of its last submission is
      executed; every proposal and verdict returned for the journal (D-022)

### 7. `execution` — orders out
- [x] Checks on paper first, since their answers change how orders are built: a GTC
      trailing stop on a short; a buy that adds to a long while its sell stop rests ("wash
      trade"?); a flip in one order or a close then an open (D-021, D-025). Answers recorded
      in the decisions
- [x] From the verdict to orders: approved weight × equity ÷ price in whole shares (shorts
      and stop orders need them), the gap with the current position, a flip split if Alpaca
      needs it, easy-to-borrow check for shorts (`execution.py`, pure; the easy-to-borrow
      list is read from Alpaca when orders are sent)
- [x] Live price check: skip a symbol whose price moved too far since the decision
      (an opening only, beyond a quarter of its forecast range; closes always go, D-032)
- [x] Decide on the live price, in the pipeline: signals measured from the live IEX mid
      instead of the last close (about 20 minutes old at :20), D-033
- [x] Decide on the live price, in the decision: the prompt's wording and the initial stop
      use it; the sizes and the price check read the same `price` column when orders are
      sent
- [x] IOC limit orders capped by the live quote (buy at ask + buffer, sell at bid − buffer;
      buffer half the spread, at least 0.05% of the price, D-034)
- [x] Stop orders at Alpaca (`orders.py`): read the resting trailing stops, then place,
      resize or cancel one as `stops.py` says and wait until Alpaca confirms (D-035)
- [x] Send one order and record it: IOC limit (market for a close with no usable quote),
      an idempotent `client_order_id`, wait until it ends, a `TradeOrder` with its fill
      for the journal (D-036)
- [x] Stops around each symbol's trades: `before_trade`, its orders (a flip's close, then
      its opening), the position read back from Alpaca, `after_trade` (cancel or shrink
      before, D-021; a stop put back at once after a failed close)
- [x] The easy-to-borrow list read from Alpaca (`borrow_status`), for `plan_orders`

### 8. `autonomous-loop` — running on its own
- [x] Execution of the last verdict (`cycle.py`, `execute`): easy-to-borrow list,
      `plan_orders` on the decision's price, fresh quotes and `check_prices`, then
      `trade_symbol` per symbol, symbols with a reduction first; trades and notes returned
- [x] Cycle orchestrator (`run_cycle`): the cycle saved as running first (its id goes in
      the order ids), data → forecast → decision → risk → execution, the inputs, prompt,
      submissions and one `Decision` per symbol (approved size, notes, deadline) in the
      journal; orders only when the market is open
- [x] Failure handling: a failed or hung external call ends the cycle without orders and is
      journaled; time limit on the whole cycle
- [x] Dry-run mode (everything except sending orders, D-039)
- [x] Logs: each step of a cycle, and a summary at its end (each decision with its approved
      size and notes, each order sent), so a run in the terminal shows what Kelly did
- [x] Scheduler worker: cycles at 10:20, 12:20 and 15:20 New York time on trading days
      (SIP bars are 15 minutes delayed); a plain loop in its own process, next to the API,
      running the cycles in its main thread (the time limit's alarm needs it, D-038),
      `--dry-run` option (D-040)

### 9. `deploy` — go live
- [x] Dockerfile for the backend: API and forecast/decision modules, Timestral weights in a
      volume (D-029)
- [x] Journal inspection: `python -m kelly.journal <id>` prints one cycle (inputs, prompt,
      submissions with their verdicts, decisions, orders and fills), to debug without SQL
- [x] First orders on the test account: one cycle without `--dry-run` during a session
      (`worker --once`); check the fills, the stops resting at Alpaca, partial fills, and
      that the position read right after a fill is up to date (cycle 2, D-036)
- [x] The side the risk engine kept saved with each decision (`approved_direction`), before
      the production journal fills up: a position kept while the market is closed read as
      the LLM's proposal (flat)
- [x] The journal on a managed Postgres in production (Neon): a Postgres driver, stale
      connections checked before use; SQLite stays the local default (D-041)
- [x] Docker Compose: the API and the worker from the same image, restarted if they stop;
      the database is the remote URL, not a container
- [x] Deploy on merge: when CI passes on `main`, GitHub Actions runs `deploy.sh` on the VM
      over SSH, with a key that can run nothing else; the worker is never restarted during
      a cycle (D-043)
- [x] Deploy to the VM with the production Alpaca account (D-030), document it in the
      README. **Kelly starts trading live.**

### 10. `read-api` — data for the dashboard
- [x] Unrealized P&L read with each position (for the dashboard; the cycle does not use it)
- [x] Endpoint `/portfolio`: the book now from Alpaca (equity, gross and net exposure
      against the risk engine's limits, positions with their stop), each position with the
      thesis Kelly holds it for, from the journal (D-044)
- [x] Endpoints `/cycles` (newest first: status, the equity each cycle saw, its decisions;
      Kelly's curve and timeline) and `/cycles/{id}` (inputs, prompt, the LLM's
      submissions, decisions, orders and fills) (D-044)

### 11. `dashboard` — the read-only view
- [x] API client and page layout: the API is called on the server only, its answers cached
      a minute (Cache Components); a failed call is shown, not thrown (CI builds with no API)
- [x] API types generated from the backend's OpenAPI schema (`openapi-typescript`), checked
      in CI: the pydantic models are the one definition
- [x] The cycles list carries SPY's price and the gross and net exposure each cycle found,
      from the journal's inputs: what the charts need, nothing new recorded
- [x] Equity with SPY as the market's reference (both indexed to 100 at the first cycle: one
      axis; not a benchmark, SPY is always 100% long), gross and net exposure against the
      risk engine's limits; each ends at the book now
- [x] Dates in the visitor's own time zone and language (formatted in the browser: the
      cached server pages show UTC until then), New York's market time on hover
- [x] Fix seen in the first production cycle: an invalidation within half a cent of the
      noise or max-loss bound is the agent's own level, not "moved from 717.45 to 717.45"
- [x] Open positions table: side, weight, unrealized P&L and the stop resting at Alpaca;
      each row opens to the thesis Kelly holds it for (reasoning, target, invalidation,
      horizon, the risk engine's note)
- [x] Decision timeline: the last ten cycles, newest first, each with its status and
      equity, what the LLM proposed and what the risk engine kept, with its note; flat
      symbols folded into one line; failures dimmed, dry runs one dimmed line
- [x] The journal keeps each cycle's forecasts: 7 quantiles per hour ahead and the last 24
      closes per symbol (about 20 KB a cycle), for the fan charts and live calibration
      (D-046)
- [x] Cycle page: signals, the LLM's reasoning and submissions with the risk engine's
      verdicts, orders and fills; the timeline links to it
- [x] Forecast fan charts on the cycle page, for the cycles that kept their forecasts:
      per symbol, the last 24 closes, the median and the 50/80/90% ranges for the 7 hours
      ahead, and the agent's target and invalidation where it took a position
- [x] Positions and cycles on their own pages; the overview keeps the charts
- [x] Sidebar with icons, contrasted titles and cards
- [x] Key figures on the overview: P&L since the start against SPY, unrealized P&L,
      exposure, last cycle
- [x] Decision timeline as a chat with the agent: one message from Kelly per cycle, the
      risk engine's reply when it bounded or changed something, a heading per day
- [x] The journal keeps each cycle's LLM conversation: the agent's messages, its tool
      calls and their answers, the risk engine's verdicts (D-047)
- [x] The cycle page shows the whole loop as a chat: reasoning, tool calls, verdicts
- [x] Deploy, 1/3: the API asks for a token, which the dashboard sends from its server
      (D-049)
- [x] Deploy, 2/3: HTTPS in front of the API on the VM (Caddy), port 8000 no longer
      published
- [x] Deploy, 3/3: the dashboard on Vercel

### 11b. `cycle-page` — one cycle, read symbol by symbol
- [x] Header: the cycle's date as its title, then its number, status and duration; key
      figures in tiles (equity, market, the book's exposure before and after the cycle)
- [x] One card per symbol: its fan chart beside Timestral's numbers (P(up), median return,
      range width); replaces the signals table and the grid of fans
- [x] The risk engine's notes in plain words ("kept at +0.0546: change below 0.02" →
      "Kept at long 5.5%: the change was under 2 points, too small to trade"), tested
      with Node's own test runner, run in CI (D-050)
- [x] In each card, the position before → after in its header, with those reasons; a
      panel opens to the reasoning, levels, raw notes and the orders; a symbol flat before
      and after starts closed

### 11c. `positions-page` — the book and its history
- [x] Menu: each page's name beside its icon on a wide screen; icons only on a phone
- [x] P&L in color: green for a gain, red for a loss, the sign kept beside the color; on a
      phone the stop moves to the second line, so the table fits without scrolling
- [x] `GET /orders`: Kelly's trades and the stops that filled, newest first, by pages of
      50 read from the journal, each with its fills, average price and cycle (no realized
      P&L: Alpaca gives none, and computing it needs the whole history)
- [x] Order history on the Positions page: one row per order, a link to its cycle, stops
      marked, its fills when opened; "Newer / Older" links in the URL (`?page=2`)

### 11d. `dashboard-polish` — clearer and live
- [x] Menu: a blue dot beside the active page
- [x] Order history: a skeleton of rows while the orders load, so the page does not jump
- [x] Overview and Positions refresh on their own every minute while the tab is visible
- [x] `/portfolio` gives SPY's last trade: on the Overview, SPY's curve ends now, like
      Kelly's, to compare them live
- [x] Cycles page: one card per cycle with its outcome (status, equity, the book it kept)
      and a clear link to its page; the proposals and the risk engine's notes stay there

### 11e. `cycles-list` — what each cycle changed
- [x] What a cycle changed in the book, against the last cycle before it that traded:
      opened, closed, flipped, grown or cut by 2 points or more (drift below that is not a
      change); weights signed, a short is "−4.5%"; tested
- [x] Cycles page: one line per cycle (time, equity and its change, what changed, net
      exposure), the whole line a link; the status only when it is not "done"
- [x] A cycle's orders, in each symbol's card: when the last fill came, and "stop" on a
      trailing stop that filled between cycles, as in the order history; no symbol column
- [x] Fix: the fan charts showed each bar at its start, an hour before its close; each
      point is now shown at its bar's end (a 15:20 cycle's last close reads 15:00, not 14:00)

### 11f. `kelly-avatar` — Kelly's portrait
- [x] The avatar and the favicon: the bust of a generated illustration (Kelly in a blue
      "K" shirt, a rising green arrow) in place of the drawn SVG portrait

### 11g. `wider-universe` — beyond tech
- [x] JPM, LLY and WMT join the universe: finance, health and consumer staples, each with
      news before about 90% of the cycles (for step 13); all easy to borrow (D-063)

### 12. `evaluation` — are the decisions sound?
- [x] Rolling backtest of Timestral against naive baselines: CRPS, MASE, quantile coverage,
      and p_up calibration in the risk engine's bands (D-028)
- [x] Live calibration: compare past forecasts with what happened (D-051)
- [x] Rationale check: every number cited by Kelly appears in its inputs (D-052)
- [ ] Self-consistency: sample several decisions, measure agreement
- [ ] Ablation replay (full agent, Timestral-only, LLM-only, buy-and-hold) with hidden tickers
- [ ] Target comparison: Timestral on prices vs on returns, compared on calibration (D-019)
- [x] Exposure-adjusted return: Kelly against SPY held at Kelly's own net exposure between
      cycles; the gap is what its picks and sides added (noise over a few days: say so)
      (D-053)
- [x] Stops between cycles: each cycle journals the trailing stops that filled at Alpaca
      since the last one, and the exposure-adjusted benchmark cuts its segments at them
      (D-055); the evaluation counts the stops hit against the positions opened (D-025)
- [x] Evaluation page, 1/3: `/evaluation` in the API, the live calibration, the rationale
      check and the exposure-adjusted return computed from the journal
- [x] Evaluation page, 2/3: the backtest's results frozen in a JSON file, served by
      `/evaluation` (6 minutes of Timestral: not on each call)
- [x] Evaluation page, 3/3: the page in the dashboard
- [x] Backtest refreshed on 60 sessions instead of 30: p_up has no direction in any band,
      so D-023's 0.55 stays as a turnover filter, not an edge (D-028)
- [x] Actual closes on the fans, 1/2: `/cycles/{id}` returns the closes of the forecast
      hours once known (D-051)
- [x] Actual closes on the fans, 2/2: the cycle page draws them over the fans

### 13. `news` — bonus, optional
The question: do news make Timestral's forecasts better (ranges, direction)? Answered by
the backtest, with a rule set before running it; adopted live only if it holds.
- [x] Coverage first (`scripts/news_coverage.py`): over the 60 sessions, Alpaca news tags
      no article with SPY, XLK, XLF, XLE or XLV and 4 with QQQ; AAPL, MSFT and NVDA get
      about 4 a session (news in the 24 hours before 92–99% of origins), one source, one
      symbol each, 62% published outside market hours; scoring them all is about 0.04M
      tokens. GDELT dropped
- [x] Fetch news (`data/news.py`): one article per symbol of ours, by publication time;
      tested with a mocked client
- [x] Scores kept in the journal (`news_score`): one row per article, symbol and prompt
      version, so live and backtest read the same scores and none is paid for twice
- [x] Mistral Small 4 scores each article for its symbol (sentiment, relevance; structured
      output), only the articles not scored yet (`python -m kelly.data.news_scores`, D-002)
- [x] Hourly past covariates per symbol (`data/news_covariates.py`): sentiment against the
      symbol's earlier mean, times relevance, and log(1 + articles), both halved every
      session; an article counts from the first bar closing after it (overnight news on
      the first bar) (D-058)
- [x] Ablation (`evaluation/news_ablation.py`), on the 6 stocks with news: base, news,
      and a placebo (the same news six weeks late), paired, with a bootstrap by day; the
      rule set before running it (D-059)
- [x] Result: CRPS 0.4% better with news, but as much with the placebo: the rule says no,
      the news stay out of the forecast (D-059)
- [x] Diagnostic, not in the rule: a fourth variant with the news at random times helps
      as much, so the gain is Timestral's response to one more covariate (D-059)
- ~~Only if the rule holds: a shadow forecast in each cycle (with and without news, both
      journaled), the live one with news~~ (the rule did not hold)
- [x] The news code moved to `kelly/experiments/news/`, apart from the code Kelly runs:
      no cycle imports it (a test checks), its table has its own metadata, so the
      production journal never gets it (D-062)
- [ ] A `get_news` tool for the agent, and the news on the cycle page
- [ ] End-of-day reflection (D-022): dropped

### 13b. `earnings-dates` — earnings as a known-future event
Earnings move a stock more than any other scheduled news, and their dates are known
months ahead: a flag Timestral can see before the release, like FOMC and CPI days (D-018).
- [x] Earnings dates from the SEC (`scripts/earnings_dates.py`): each 8-K with item 2.02
      of the 6 stocks, its acceptance time (UTC, read in New York time) saying before the
      open or after the close; 49 releases since 2025-01-01
- [x] The dates kept by hand in `data/calendar.py`, as the session the price reacts in
      (the next one for results after the close), with tests (D-060)
- [x] An `earnings_day` flag per symbol in the known-future covariates (0 for the ETFs),
      passed by the backtest
- [x] The flag in the live forecast too: the pipeline passes the symbol (decided before
      the ablation, D-060)
- [x] The ETFs get no `earnings_day` column: their forecasts as before (D-060)
- [x] The backtest takes its symbols, sessions, earnings dates and origin hours, and
      can skip forecasts, for the ablation
- [x] Ablation (`evaluation/earnings_ablation.py`): base, flag and a placebo two weeks
      late, 250 sessions, one origin a day at 15:00; the rule committed before the run
      (D-061)
- [x] The ablation run, its result in D-061: the flag taken out of the live forecast
- [x] Moved to `kelly/experiments/earnings/` (dates, flag, SEC script, ablation), apart
      from the code Kelly runs; `data/calendar.py` back as on `main`; the backtest takes
      a generic `extra_known` instead of `earnings` (D-061, D-062)
- [ ] Later: a risk-engine rule on earnings (no new position
      in the 2 sessions before a stock's results, or a smaller one), which needs the
      upcoming dates from the companies' announcements (the SEC only has past ones)

### 14. `hardening` — ready to hand over
- [x] Retries, 1/2: a Mistral call that gets a 429 or 5xx, or loses its connection, is
      tried again for up to 2 minutes (D-056)
- [x] Retries, 2/2: a cycle that failed before sending any order runs again once, 5 minutes
      later, if the market stays open 30 minutes more (D-056)
- [ ] Optional: real alerts. For now a failed cycle is an error in the worker's log;
      D-056 says how to send one (webhook or ntfy, a dead man's switch)
- [ ] When Kelly has run past 100 cycles (about 6 to 7 weeks at 3 a session): pages on
      the cycles page, "Newer / Older" in the URL like the order history; `/cycles` takes a
      `page`, and each page reads one cycle more than it shows, so its last line still has
      a cycle before it to compare with
- [x] README: how to run, test and deploy; link to the dashboard
- [x] Evaluation report: [`evaluation.md`](evaluation.md) and the README's results

### 15. `backend-structure` — a backend a newcomer can read
Allowed exception to the 5-file rule for this step: moving modules touches every import and
test, and splitting such a commit would leave the code broken in between. Each commit still
does one thing, and says in its message which files only moved.
- [x] Folders instead of a flat package: `data/`, `forecast/`, `agent/`, `risk/`,
      `execution/`, `evaluation/`, `api/`, with `cycle.py`, `worker.py`, `settings.py` and
      `journal.py` at the root (the journal becomes a folder when it is split, below);
      `paper_checks` goes to `scripts/`; the tests follow the same folders. Files move, no
      logic changes; `main` becomes `api/app`, `known_future` `data/calendar`, and a module
      named like its folder takes the name of its role (`forecast/timestral`,
      `risk/engine`, `execution/planning`, `evaluation/report`); README, Dockerfile, CI and
      the frontend's `api-types` follow the new module paths
- [x] Shared settings and constants in one place: `UNIVERSE`, `NEW_YORK`, one cached
      `Settings`, one function that builds the Mistral client
- [x] Journal split: tables, queries (one cycle query with its status filter instead of
      five) and the text view of a cycle; the deadline rules move to the risk engine
- [x] Each function where it belongs: `execute` moves from `cycle.py` to execution; the
      shared scores (CRPS, p_up bands, summaries) to `evaluation/metrics.py`, no longer
      imported from the backtest
- [x] Duplicates removed: one `edge_side(p_up)`, one weights/exposure function, one parser
      for tool arguments, one reader for SPY's price in a cycle's inputs
- [x] A cycle's inputs as a typed model instead of a free dict
- [x] Checks that protect money raise explicit errors, not `assert` (skipped under
      `python -O`); the gross limit handles a book of fixed positions alone above it
- [x] Tests: a `conftest.py` (journal engine) and shared factories instead of helpers
      copied in each file
- [x] Comments keep the why and drop what the code already says
- [x] `decisions.md` matches the code (no news step yet, statuses up to date), with a
      one-page summary of the decisions that matter

### 16. `partial-fills` — orders that fill whole
Alpaca's paper account fills an order in pieces (19 of Kelly's 30 production orders filled
only partly), and an IOC order cancels the rest after the first piece: a flat decision can
leave shares, an opening stays short of its size.
- [x] Measure the partial fills in the production journal (a read-only query)
- [x] Closes and reductions go as DAY market orders, waited for until filled: a flat
      decision ends flat (not IOC: an IOC market order also cancels what did not fill)
- [x] Openings fill whole at a capped price: a DAY limit order, cancelled after the wait
      (chosen from a test on the test paper account: IOC filled 51/100, DAY 100/100); the
      price check (D-032) stays
- [x] Dashboard: a position the last cycle decided flat says it is closing, not "not
      opened by Kelly" (the cycle page already shows filled against planned shares per
      order)
- [x] `decisions.md`: D-057, DAY orders, closes at market, openings at a capped limit

### 17. `final-cleanup` — a repository ready to hand over
- [x] Docs in `docs/` (plan, decisions); the plan reads as a record of the build, not a
      to-do list; the decisions summary up to date with the experiments
- [x] The generated `frontend/AGENTS.md` out of the repository; full author name in
      `pyproject.toml`
- [x] The evaluation report (`docs/evaluation.md`), the experiments and operations moved
      out of the README (`docs/experiments.md`, `docs/operations.md`)
- [x] A shorter README: pitch, screenshots, diagram, results, one quickstart for backend
      and frontend, layout, links
- [x] D-057 to D-062 confirmed (Proposed → Decided); the universe entry, numbered D-058
      twice after two branches merged, renumbered D-063, and the entries put back in order

### 18. `neutral-decisions` — decisions written for any reader
- [x] The decisions' reasons stated for themselves, not for an assignment or a
      presentation: the Kelly criterion note, the demo account (now production), the one-week
      framing and the credit budget, reworded without changing any choice

### 19. `prompt-signals` — signals the agent cannot misread
In 4 of cycles 5 to 13 (8, 9, 12, 13), Kelly's theses cite `last_close` as the live price;
in cycle 12 it also read `median_price` from the column next to it. Its directions still
followed `p_up`, read right every time, but some theses, targets (MSFT and LLY in cycle 12)
and one keep (XLF short, cycle 9) rest on the wrong numbers.
- [x] Measure it on the production dashboard: each submitted thesis against its cycle's
      signals table
- [x] The prompt's signals as one line per symbol, each value named, instead of a wide
      table; `last_bar` and `last_close` out of the prompt (kept in the journal)
