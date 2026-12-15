# Decisions

Why the project is built the way it is. One entry per decision, newest at the bottom.

Status: **Decided** (we agreed on it) or **Proposed** (suggested, not yet confirmed).

## Summary: the decisions that matter

**What Kelly is.** A fixed pipeline, not a free-roaming agent (D-006): three times a
trading day, at 10:20, 12:20 and 15:20 New York (D-040), it reads hourly bars (D-008,
D-015), forecasts them with Timestral-209M on CPU (D-009), lets Mistral Large 4 decide
(D-002), and sends what the risk engine approves to an Alpaca paper account.

**The LLM proposes, code decides (D-005).** Mistral sees the forecasts and positions and
submits one target per symbol, each with a thesis, a stop and a horizon (D-021). The risk
engine, plain code without I/O, enforces the limits and sends its verdict back; the LLM may
revise twice, and the last verdict is executed (D-022, D-024).

**The book.** Long/short to use the whole forecast, without leverage: at most 15% per
symbol, gross 100%, net ±50% (D-003). No position opens on a near coin flip: p_up must be
at least 0.55 or at most 0.45 (D-023). Past its horizon, a position must re-qualify as if
new (D-027). Nothing changes while the market is closed (D-026).

**Protection.** Every position has a trailing stop resting at Alpaca, outside the
forecast's noise and within a 5% max loss (D-025). Openings are limit orders capped by
the live quote, never chased (D-016, D-034); an opening waits if the price moved too far
since the decision (D-032). Closes and reductions go at market, so a flat decision ends
flat; every trade is a DAY order cancelled after a minute, so it fills whole (D-057).

**Failure.** Fail loud, at cycle level (D-014): any error or the 20-minute limit ends the
cycle as failed, journaled; the next starts afresh from Alpaca's positions (D-038). A cycle
that failed before any order runs once more (D-056).

**Everything is auditable.** The journal keeps each cycle in full: inputs, forecasts,
the LLM conversation, decisions, verdicts and orders (D-020, D-037, D-046, D-047).

**Is it any good? Measured, not assumed.** The backtest scores Timestral against naive
baselines (D-028); live calibration checks the forecasts Kelly actually saw (D-051); the
rationale check looks up every number Kelly cites (D-052); the return is compared with
SPY held at Kelly's own net exposure (D-053).

**Tested, not kept.** News scored by Mistral Small 4 (D-058, D-059) and earnings dates
(D-060, D-061) were each tested as Timestral covariates against a placebo, under a rule set
before the run; neither passed, so neither is used live (D-062). The end-of-day reflection
is dropped (D-022).

---

## D-001 — Backend in FastAPI (Python), frontend in Next.js

- **Date:** 2026-12-07 · **Status:** Decided
- **Choice:** Python 3.12 with FastAPI for the backend and the agent; Next.js (TypeScript) for
  the dashboard.
- **Why:** both are widely used for ML services and dashboards, and we know them well. Python is
  required anyway: Timestral, `mistralai`, `alpaca-py` and the data libraries are Python.
- **Alternatives:** a single Python app with a Streamlit dashboard (faster to build, but looks
  less like something shipped to a client).

## D-002 — Mistral models for everything LLM-related

- **Date:** 2026-12-07 · **Status:** Decided
- **Choice:** Mistral Large 4 for trading decisions, Mistral Small 4 for news extraction,
  Timestral for forecasts.
- **Why:** the project shows Mistral's models working together end to end. Large 4 is the
  most capable model for multi-step reasoning with tools; Small 4 is cheap enough to run
  over many news articles.
- *Update 2026-12-10: the news step (step 13) is not built, so Small 4 is not used yet.*
- *Update 2026-12-11 (Decided): Small 4 (`mistral-small-2603`, the dated id so a kept
  score keeps meaning one model) scores each article for its stock: sentiment from -1 to 1
  and relevance from 0 to 1, in structured output, at temperature 0, one call per article
  and symbol (`data/news_scores.py`). Cost is no longer the reason: the 60 sessions hold
  about 1,200 articles, about 0.1M tokens. Small 4 because the task is short and needs no
  reasoning; no comparison with Large 4 was run. The prompt has no date, so what the model
  may know of the days after weighs less. First scores lean positive (a partnership
  announcement at +0.8), and the model does not know the price (a price target below the
  stock's price read as good news): the ablation will say whether the scores carry
  anything; a new prompt version would be scored next to this one.*

## D-003 — Long/short book instead of long-only

- **Date:** 2026-12-07 · **Status:** Decided
- **Choice:** the agent can open longs and shorts on each symbol, on an Alpaca margin paper
  account, cash-collateralised (margin is used only to allow shorts, never for leverage).
  Limits: each position between −15% and +15% of equity, gross exposure ≤ 100%, net exposure
  between −50% and +50%.
- **Why:**
  - The track record starts short. With long-only, if the market falls, the best the agent
    can do is sit in cash: a week of "did nothing" shows nothing.
  - It uses the whole Timestral forecast. A confident "down" forecast becomes a short instead
    of being thrown away.
  - It is simple to explain: for each symbol, Timestral says where the price is likely to go
    and how sure it is; the LLM checks that against context, then goes long or short,
    sized by conviction.
  - It is still a small portfolio: a long/short book of a dozen liquid symbols.
- **Trade-offs:** shorts carry theoretically unlimited loss (handled by the per-position cap
  and the stops, with a max loss per position, D-025) and, in live trading, a borrow fee and the dividends of the
  shorted stock (Alpaca paper trading simulates neither).
- **Constraints this brings:** shorts only on easy-to-borrow symbols, in whole shares (Alpaca
  does not short fractional shares).
- **Alternatives:** long-only with cash (rejected for the reasons above); leveraged long/short
  (rejected: adds risk without showing anything more about the agent).

## D-004 — No crypto in the universe

- **Date:** 2026-12-07 · **Status:** Decided (follows from D-003)
- **Choice:** only liquid US ETFs and large caps.
- **Why:** Alpaca cannot short crypto, so it does not fit the long/short book. We first
  considered BTC/ETH to show trading activity on weekends.

## D-005 — The LLM proposes, plain code decides (risk engine)

- **Date:** 2026-12-07 · **Status:** Decided
- **Choice:** every LLM proposal goes through a deterministic risk engine (position limits,
  exposure, market hours, stops, max loss per position) before any order is sent. Every change it makes
  is logged.
- **Why:** an LLM can make mistakes; limits that protect money must not depend on it. This is
  what a client would expect, and it gives a measurable signal (how often proposals are
  trimmed or rejected).

## D-006 — Fixed pipeline with one decision step, not a free-roaming agent

- **Date:** 2026-12-07 · **Status:** Decided
- **Choice:** each cycle runs data → Timestral → LLM decision → risk → execution →
  journal. The LLM has tools to inspect the inputs, but the order of steps is fixed in code.
  *Update 2026-12-10: a news step was planned between Timestral and the LLM (step 13);
  it is not built.*
- **Why:** predictable, testable, and every cycle can be replayed from the journal. That is
  what lets us show that decisions are sound.

## D-007 — Our own thin agent loop on the `mistralai` SDK

- **Date:** 2026-12-07 · **Status:** Decided
- **Choice:** chat completions with function calling and structured outputs, in our own loop.
- **Why:** full control over prompts, tool calls and logging; easy to replay a cycle exactly.
- **Alternatives:** Mistral's Agents / Conversations API (less code, but state lives on the
  server and replay is harder).

## D-008 — Hourly bars, about 3 decisions per trading day

- **Date:** 2026-12-07 · **Status:** Decided
- **Why:** daily bars would give only 5 decisions a week, too few to show anything.
  Hourly gives 15–20 decisions while staying far from high-frequency noise.

## D-009 — Timestral-209M run locally on CPU

- **Date:** 2026-12-07 · **Status:** Decided
- **Why:** Timestral runs on CPU, with no GPU to pay for; 209M is the most accurate size and fast enough
  (around 100 ms per forecast). Can drop to 123M (almost the same accuracy) if memory on the
  server is tight.

## D-010 — Project name

- **Date:** 2026-12-07 · **Status:** Decided
- **Choice:** **Kelly**, used both for the project and as the agent's persona (the dashboard
  and journal read like *"Kelly went long XLE at 8%: …"*).
- **Why:** named after John Kelly, author of the *Kelly criterion*, the classic formula for
  sizing a bet by how confident you are. That is what the agent does: it sizes each long or
  short by conviction and by the uncertainty of Timestral's forecast. It is also a friendly,
  ordinary first name, which suits an agent persona and makes rationales easy to read.
- **Alternatives considered:**
  - Winds and sailing: Sirocco, Bora, Libeccio, Vane, Tack, Telltale, Sextant, Phare.
  - Time and foresight: Kairos, Almanac, Fathom, Augur, Tempo, Quantile.
  - Mistral-style: Tradestral (could be mistaken for a real Mistral product).
  - People: Bachelier / Louis (founder of quantitative finance), Laplace, Mandelbrot, Thorp
    (long/short pioneer), Thales (also a large French defence company), Émilie du Châtelet.
- **The Kelly criterion:** the sizing is inspired by it (bigger when the forecast is
  confident and the range narrow), but capped by the risk engine, since full Kelly is known to
  be far too aggressive with noisy probability estimates.

## D-011 — Work in small branches and small commits

- **Date:** 2026-12-07 · **Status:** Decided
- **Choice:** the plan is split into big steps and small steps instead of days. One big step =
  one branch = one pull request; one small step = one commit. A commit modifies at most 5 files
  (exceptions such as the initial skeleton are announced first) and changes as few lines as
  possible.
- **Why:** every change must stay reviewable and explainable by the people who own the code.
  Small, focused commits are easy to review, to explain, and to revert. The git history also
  tells the story of how Kelly was built.
- **Trade-off:** slower than large AI-generated changes, and some steps need careful splitting
  to stay under 5 files.

## D-012 — mypy as the type checker

- **Date:** 2026-12-07 · **Status:** Decided
- **Choice:** mypy, with the `pydantic.mypy` plugin, runs in the checks (and later in CI).
- **Why:** it works with pydantic-settings without workarounds: the plugin knows that settings
  fields come from the environment, so `Settings()` with no arguments type-checks.
  It is also the reference checker, the most conventional choice.
- **Alternatives:** basedpyright (faster, finer type inference, great in the editor, but no
  plugins: pydantic-settings needs `# pyright: ignore` comments where `Settings()` is built).
  Using basedpyright in the editor while keeping mypy as the reference in CI stays possible.

## D-013 — pydantic-settings for configuration

- **Date:** 2026-12-07 · **Status:** Decided
- **Choice:** one `Settings` class reads the API keys and database URL from the environment or
  `backend/.env`.
- **Why:** the standard companion of FastAPI. It validates types, fails at startup when a key
  is missing (rather than in the middle of a trading cycle), and `SecretStr` keeps keys out of
  logs.
- **Alternatives:** a plain dataclass reading `os.environ` (no new dependency, but no `.env`
  loading or validation, and more code to explain).

## D-014 — Fail loud on external errors, handle them at cycle level

- **Date:** 2026-12-07 · **Status:** Decided
- **Choice:** functions that call Alpaca (and later Mistral, FRED, GDELT) do not catch errors.
  The cycle orchestrator does: any failure before execution ends the cycle **without sending
  orders**, the error goes to the journal, and the next scheduled cycle tries again. A time
  limit on the whole cycle covers calls that hang.
- **Why:**
  - Catching an error and returning a default is dangerous. If reading positions returned an
    empty list on failure, Kelly would believe its book is flat and could reopen every
    position, doubling its exposure. A failed read must stop the cycle, not lie.
  - Missing one cycle out of about 3 a day costs nothing; trading on wrong data can cost a lot.
  - One place handles failures, instead of try/except scattered in every module.
- **What the Alpaca SDK already does:** retries 429 and 504 three times, 3 seconds apart.
  It does not retry 500/502/503 or network errors, and sets **no timeout** on its HTTP
  requests (a hung call would block forever), hence the cycle time limit.
- **Later (step 14, hardening):** retries for transient server and network errors, alerts.

## D-015 — Market data: SIP bars to decide, live IEX quote to execute

- **Date:** 2026-12-07 · **Status:** Decided
- **Choice:**
  - **Deciding** (Timestral and the LLM) uses hourly bars from the **SIP** feed: the
    consolidated tape of all US exchanges. Prices are adjusted for splits and dividends, only
    the regular session is kept, and only complete bars.
  - **Executing** will use the **IEX real-time** quote: a staleness check (skip a symbol whose
    price moved too far since the decision) and IOC limit orders capped by that quote (D-016).
  - Cycles run at about **:20 past the hour**.
- **Why:**
  - Alpaca's free plan gives real-time data from IEX only (one exchange, about 2–3% of US
    volume), but **historical SIP data for free**, except the latest 15 minutes. Kelly decides
    on completed hourly bars, which are historical data: SIP gives exact prices and full
    volumes at no cost. IEX volumes would be a small, noisy sample. (Timestral forecasts the
    close only, D-019: volume is kept for later use, not fed to the model yet.)
  - A 15–20 minute delay is small against Kelly's horizon (hours). Intra-hour swings are the
    noise it does not try to trade.
  - But prices move within the hour, and acting on a stale price can mean buying high and
    selling low. Hence the live check at execution: on liquid symbols, IEX's live quote is
    close to the whole market's. Limit orders cap the price paid.
  - A bar still open at the end of the request window would look like a quiet hour (few
    minutes of volume), so it is dropped.
- **Alternatives:** IEX bars only (free, real time, but partial volumes); Algo Trader Plus
  ($99/month, real-time SIP: not needed for an hourly horizon).
- **Also:** pandas for bars (declared explicitly, it came with alpaca-py), and pandas-stubs
  (dev only) so mypy checks the data code.

## D-016 — Execution: IOC limit orders capped by the live quote

- **Date:** 2026-12-07 · **Status:** Decided
- **Choice:**
  - Orders are **limit orders, time in force IOC** (immediate-or-cancel). Since D-057,
    trades are DAY orders cancelled after the wait, and closes and reductions go at market.
  - **Buy:** limit = IEX ask + a small buffer. **Sell:** limit = IEX bid − a small buffer.
  - What cannot fill at once is cancelled. **No retry within the cycle**: the next cycle
    computes "target − actual positions" again, with fresh data.
  - Every unfilled or partly filled order is journaled; the **fill rate** is shown on the
    dashboard.
- **Why:**
  - Alpaca matches orders against the **NBBO** (best price across all exchanges). The IEX
    quote is wider than the NBBO, so a limit at IEX ask + buffer is immediately marketable and
    **fills at the real best ask**: the limit is only a price cap. A limit at the IEX midpoint
    could sit below the real ask and never fill.
  - It fails to fill only if the price jumps past the cap between reading the quote and the
    order arriving: exactly when not trading is the right call. Kelly never pays more than a
    known price above the one it decided on.
  - IOC leaves **no open order between cycles**: no forgotten order filling hours later at a
    price nobody decided on. Partial fills (Alpaca paper gives random ones about 10% of the
    time) are handled the same way.
    **One deliberate exception (D-021):** each position's protective stop rests at Alpaca as a
    GTC order. It is placed and moved by code at a level the agent chose, and it can only
    reduce risk: closing a position, never opening one.
  - Reconciling from actual positions makes a non-fill harmless: it is not a stuck state.
- **Alternatives:** market orders (always fill and simpler; slippage tiny on liquid ETFs in
  regular hours, but no price cap in a fast market or near the open and close). Limit orders
  that stay open (day orders): rejected, they can fill long after the decision.
- **Order size and book depth:** not modelled. Kelly's largest order (15% of $100k, about 20
  SPY or 115 NVDA shares) fits within the best price level of these symbols; Alpaca paper does
  not check size against displayed liquidity, and Alpaca offers no stock order book data. With
  real size, cap orders at a fraction of displayed size or average volume, or split them
  (TWAP/VWAP).
- **What paper trading does not simulate** (Alpaca docs): market impact, slippage due to
  latency, queue position, price improvement, regulatory fees, dividends, borrow fees.

## D-017 — FRED public CSV for macro past covariates

- **Date:** 2026-12-07 · **Status:** Decided
- **Choice:** VIX close (`VIXCLS`) and 2- and 10-year Treasury yields (`DGS2`, `DGS10`), read
  from FRED's public CSV download, as daily **past** covariates for Timestral.
- **Why:**
  - VIX measures market fear and the yields the rate regime: context a price series alone
    does not carry, and both move all the symbols of the universe together.
  - The CSV download needs no API key: one less secret to manage, nothing to sign up for.
- **Rule for aligning with hourly bars:** a value is used only once FRED has posted it, with
  the same lag in the history as live (otherwise backtests would see figures not yet out).
  VIX dated D is posted the next morning: used from D+1. Treasury yields come later (on a
  Monday afternoon, Friday's are still missing): used from D+2 business days. The latest
  usable value is carried forward. Business days ignore market holidays, so right after one
  a value can be used a day early: a small residual look-ahead, accepted.
- **Holidays:** a day when the bond market is closed but stocks trade (Columbus Day,
  Veterans Day) has no rate value: carried forward like any missing value.
- **Alternatives:** the FRED API with a key (same data, one more secret); Alpaca has no macro
  data.

## D-018 — Known-future covariates: calendar, hand-kept event dates

- **Date:** 2026-12-07 · **Status:** Decided
- **Choice:** for every future hourly bar, Timestral gets:
  - **session hour** and **weekday**, passed as numbers (see D-019 for why not categories);
  - **FOMC decision day** and **CPI release day** (0/1), from date lists kept by hand in
    `known_future.py`, with their sources;
  - **early-close day** and **day before a market holiday** (0/1), from Alpaca's market
    calendar.
- **Why:**
  - These are the only things known for sure about the future: the clock, and events
    scheduled months ahead. Rate decisions and inflation figures move the whole market;
    half days and days before a long weekend are quieter, with lower volume.
  - Event dates change a few times a year and are published long in advance: fetching them
    during a cycle would add a failure point for no gain. The lists end in December 2026 and
    must be extended before 2027.
  - Holiday flags come from the calendar Kelly already reads: no list to maintain.
  - The calendar also decides which bars exist (`session_bar_starts`): bars are kept only at
    its session hours, so pre-market, after-hours, the overnight session (23/5 trading, live
    since 2026-12-06) and early-close afternoons are left out. Overnight moves still show up
    in the next morning's first bar.
- **Not yet:** earnings dates (none for the universe in the first weeks of trading; needed for
  backtests). Planned with the news covariates (step 13).
  *Update 2026-12-11: the earnings dates are kept by hand from the SEC (D-060).*

## D-019 — Timestral forecasts prices, not returns

- **Date:** 2026-12-07 · **Status:** Decided
- **Choice:** the target given to Timestral is each symbol's hourly close price. Expected
  move, P(up) and uncertainty are derived from the price quantiles (step 3.3).
- **Why:**
  - Timestral normalizes each context with its own statistics and converts back afterwards,
    so the usual objection to prices (non-stationary, different levels) is largely absorbed.
  - Timestral returns quantiles **per step**, not joint paths. With prices, the column at the
    horizon *is* the distribution of the price at the decision horizon. With returns, quantiles
    cannot be added up (the 90% quantile of a 7-hour return is not the sum of seven 1-hour
    90% quantiles), and Timestral offers no path sampling.
  - Return forecasts sit near 0 at every step: the same information reads more naturally as
    "median near the last price, range widening with the horizon".
  - Timestral clips forecasts at 0 by default (`clip_nonnegative=True`): harmless for
    prices, it would silently erase every negative return.
- **Consequence for covariates:** Timestral turns a categorical covariate into the mean
  target per category over the context. With prices, every hour gets nearly the same mean
  price (753.97 to 754.49 on SPY over 180 days, against a price spread of 16), so the
  intraday pattern is lost. `hour` and `weekday` are therefore passed as plain numbers.
- **Risks:** trend extrapolation in a strong rally or crash (not seen in the first SPY run,
  where the median stayed flat); old regimes in a long context (how far back to look is a
  parameter to tune).
- **Check planned:** step 12 compares a price target with a returns target on calibration.
  If returns calibrate better, the target changes and this entry records the evidence.
- **Alternatives:** returns (standard in finance: stationary, comparable across symbols) or
  log prices.

## D-020 — Journal in SQLModel, snapshots as JSON

- **Date:** 2026-12-07 · **Status:** Decided
- **Choice:** the journal tables (`cycle`, `decision`, `trade_order`, `fill`) are SQLModel
  models. The order table is `trade_order`: `order` is an SQL keyword, and any hand-written
  query would have to quote it.
  Fixed fields (symbol, size, quantity, price) are columns; snapshots whose shape will grow
  with Kelly (inputs Kelly saw, the LLM's raw output) are JSON columns. The same code runs on
  SQLite locally and Postgres on the server (a managed one, Neon: D-041).
- **Why:**
  - A SQLModel table is also a Pydantic model, like the rest of the code: the read API
    (step 10) can return rows directly, with no second set of schemas to keep in sync.
  - JSON for snapshots means adding a signal or a news field later needs no migration, while
    the columns the dashboard filters and sums on stay typed.
  - `trade_order.client_order_id` is unique in the database too: a retried cycle cannot record, or
    send, the same order twice (step 7).
- **Money and quantities:** prices are exact decimals, `Numeric(12, 4)` (Python `Decimal`),
  not floats: a float cannot hold 0.1 exactly, and sums of prices drift. Four places, not
  whole cents, because fill prices can be sub-penny (price improvement, midpoint fills).
  Quantities are integers: Kelly trades whole shares (D-021). SQLite has no decimal type and
  stores a float, rounded back to 4 places on reading: exact for 12 digits. Postgres stores
  a true `NUMERIC`.
- **Trade-offs:** SQLModel is younger and less complete than SQLAlchemy (it is built on it,
  so SQLAlchemy stays available where needed). Tables are created at start-up, with no
  migration tool: fine while the schema is young, Alembic would be the next step.
- **Alternatives:** SQLAlchemy alone (more standard, but separate Pydantic schemas for the
  API).

## D-021 — Target positions with a thesis, stops resting at the broker

- **Date:** 2026-12-07 · **Status:** Decided
- **Context:** a trader usually opens a trade with a take-profit and a stop and then follows a
  fixed plan. If the plan is fixed in advance, the agent adds little. What should the agent
  manage, and what must code protect?
- **Choice:**
  - Kelly decides **target positions**, not trades: each cycle, a target per symbol. Closing
    is a flat target, reducing a smaller one; orders are the gap with current positions. This
    is how a portfolio manager rebalances, and it fits the journal (one record per cycle).
  - Each position carries a **thesis**, an **invalidation level**, a **target** and a
    **horizon**, written by the agent when it opens the position. Each cycle, the agent sees
    its open positions with their original thesis and decides: hold, adjust or close.
  - The invalidation level becomes a **stop order resting at Alpaca (GTC)**, placed by the
    risk engine. The take-profit stays a decision of the agent, not an order.
- **Why:**
  - What the agent adds over a fixed rule is re-judging each position with new information
    (forecast changed, news against the thesis, FOMC tomorrow) and explaining it. Without
    memory of why a position was opened, it cannot do that.
  - With about 3 cycles a day, nothing watches a position for hours between cycles. A stop
    held by the broker protects it even if Kelly is down; protections that limit losses must
    not depend on the agent running (D-005).
  - Whether the agent actually does better than a rule is measured, not assumed: step 12
    compares it with a Timestral-only rule.
- **Constraints:**
  - Alpaca refuses fractional quantities for GTC stops (and IOC orders, and short sales):
    positions are sized in whole shares.
  - A stop must be moved or cancelled whenever the position changes, or it could close (or
    flip) a position that no longer exists.
  - **Alpaca holds back the shares an open order covers.** With a sell stop on the whole
    position, a sell IOC to reduce it is rejected ("insufficient qty available"). Execution
    (step 7) must cancel or resize the stop *before* changing the position, then place it
    again for the new quantity.
  - **Checked on the test paper account (2026-12-08, `paper_checks.py`):**
    - A buy that adds to a long is **accepted** while its sell trailing stop rests: the
      stop is not cancelled before an add.
    - An order is **rejected while a market order on the opposite side is still open**
      ("cannot open a long buy while a short sell order is open", "potential wash trade
      detected": a stop sent before its entry order had filled). A resting stop on the
      opposite side does not block (above). So a stop is placed only once its trade has
      filled or been cancelled.
    - **A flip in one order is rejected** (selling 4 on a long of 2: "insufficient qty
      available"). A flip is a close, then, once it has filled, an open.
    - On paper, market fills took 10 to 60 seconds after the open, and cancels and
      replaces are not instant; Alpaca's list of open orders lags about a second. Execution
      waits for each order's final state before the next.
  - GTC orders expire after 90 days (Kelly's horizon is shorter, but a forgotten stop would
    vanish).
  - Stops trigger only in the regular session: a gap overnight or over a weekend fills at
    the next open, beyond the stop. The per-position cap bounds that loss.
- **Alternatives:** bracket orders with a fixed take-profit and stop at entry (the agent's
  only job is the entry); stops checked only at each cycle (no protection between cycles).

## D-022 — The agent sees the risk engine's verdict; a reflection after the close

- **Date:** 2026-12-07 · **Status:** Decided
- **Context:** a common way to build a trading agent is to give an LLM a shell, scripts that
  read data and place orders, and risk rules written in its prompt (for example the
  MindStudio tutorial "build an AI trading agent with Claude Code and Alpaca"). It feels like
  a "real agent" because the LLM does everything, but nothing outside the LLM guarantees the
  limits, and a stop written in the prompt only works if the agent runs and remembers it.
  Kelly keeps the opposite rule (D-005: the LLM proposes, the code decides). What is missing
  is the agent seeing the consequences of its choices.
- **Choice:**
  - **`submit_targets` tool.** Kelly's decision ends with a call to `submit_targets` (the
    target positions of D-021), not with a free answer. The tool runs the risk engine and
    returns its verdict to the agent: what was accepted, what was cut and why (e.g. "NVDA cut
    from 15% to 9%: net exposure above 50%"). The agent may revise and submit again, **at
    most twice**; it is asked to explain each revision. Whatever it submits last, the risk
    engine's version is what gets executed: the loop changes what the agent knows, never the
    limits.
  - **How the loop runs** (`llm.py`): `submit_targets` takes the schema of `Targets` in
    Mistral's strict mode, so the final structured answer is gone. A submission is checked
    like the answer was (one target per symbol shown, consistent levels); an invalid one is
    sent back and not counted. Each verdict says how many revisions are left. The agent
    accepts a verdict by ending its turn without another call; after the third submission
    the loop stops on its own. An answer with no submission gets one reminder, then the
    cycle fails (D-014). Every submission and its verdict is returned for the journal.
  - **Reflection after the close.** Once a day, after the close, Kelly writes a short review:
    what it did, which theses held or broke, what it would do differently. The review is saved
    in the journal and shown to the next cycles as notes, not as rules.
    *Update 2026-12-08 (Decided): postponed and optional, with the news (step 13).
    Trading live comes first: the reflection needs days of track record to say anything,
    and a review of the day reads best with the day's news.*
  - **No order tool.** The agent never places orders itself: execution stays in code (D-016),
    with idempotent `client_order_id`s and the stops of D-021.
- **Why:**
  - The verdict closes the loop: propose, see the effect, adjust. The agent can choose
    *which* position to trim when a limit binds (it knows its convictions; the risk engine
    only knows numbers), and the journal records why.
  - Each revision is measurable: how often the first proposal breaks a limit, whether the
    revisions converge. That feeds "how we know its decisions are sound".
  - The reflection gives the agent memory across days at almost no cost (one call a day), and
    readable text for the dashboard.
  - The fixed pipeline of D-006 is unchanged: the revision loop lives inside the decision
    step.
- **Risks:**
  - The agent may learn to propose the maximum everywhere and let the risk engine trim. The
    journal shows it (sizes against verdicts); the prompt asks for sizes it would accept as
    final.
  - A reflection drawn from one day of noise can teach a wrong lesson. Reflections are shown
    as notes, dated, and only the last few days.
  - More Mistral calls per cycle: bounded by the two revisions, a small cost per cycle.
- **Alternatives:** an order tool for the agent, with limits in the prompt (rejected: the
  limits would depend on the LLM, D-005); a final answer with no feedback (the original plan:
  the agent never learns that a proposal was cut).

## D-023 — No long or short on a near-coin-flip forecast

- **Date:** 2026-12-08 · **Status:** Decided
- **Context:** in the first real calls, Kelly opened positions on p_up between 0.47 and 0.53
  (e.g. a short on XLE at p_up 0.4716, confidence 0.48). The prompt said "only when the
  forecast gives an edge" with no number, and the model read any tilt as an edge.
- **Choice:** a threshold: long only if p_up ≥ 0.55, short only if p_up ≤ 0.45
  (`MIN_EDGE = 0.05` in `risk.py`). In between, flat. Enforced by code, in two places:
  - **Before the LLM:** the prompt shows only the symbols outside the band, plus those
    Kelly holds (it must be able to keep or close them: the rule is about opening). The
    code writes the flat decision of the others, with their p_up in the rationale, so every
    cycle still has one decision per symbol. With nothing to show, the LLM is not called.
  - **After the LLM (risk engine):** opening, adding to or flipping into a long needs
    p_up ≥ 0.55, a short p_up ≤ 0.45. Filtering cannot stop a short on a symbol shown at
    p_up 0.58 because Kelly holds it. A refused add keeps the position as it is; a refused
    opening or flip goes flat (the agent asked to leave the side it held). Keeping,
    reducing or closing needs no edge.
  - The prompt still states the rule, so the model knows why some symbols are missing.
- **Why:**
  - A 7-hour forecast at p_up 0.52 is noise for practical purposes, while each trade pays
    the spread and moves the stops. Trading it adds turnover, not information.
  - A named number is explainable and testable; "when there is an edge" is not.
  - Checked on the same signals: Kelly went from 7 positions to 1 (the short on NVDA, p_up
    0.4332). With the filter, the LLM saw only NVDA: 2 tool calls instead of 11, and the
    call took about half the time.
  - A rule that limits what Kelly may do belongs in code, not in a prompt the model may
    ignore (D-005).
- **Risks:**
  - Kelly may trade very little in a quiet week, the "did nothing" outcome D-003 wanted to
    avoid. The threshold is a parameter: step 12 checks whether p_up is calibrated (does
    0.55 come true about 55% of the time?) and tunes it from that, not from the trade count.
  - **Checked by the backtest (D-028, 2026-12-11) · Decided:** it is not. Over 60
    sessions every p_up band went up about as often as the others (47% at p_up ≥ 0.55,
    46% at ≤ 0.45), and no other threshold did better. The threshold stays at 0.55, but
    as a **turnover filter**: it keeps Kelly out of most trades, and so out of the spread
    and the stops they cost. It is not evidence of an edge, and the evaluation report
    must say so. Kelly's measured strength is its ranges (stops and sizing, D-025).
  - The LLM no longer sees the whole market: a symbol at p_up 0.52 is hidden even if it
    would have told it something about the others. Accepted for now: each Timestral
    forecast is per symbol, and the LLM gets no cross-market signal from a near-50% p_up.
    To revisit if news (step 13) gives the LLM something the forecast does not have.
- **Alternatives:** no threshold (the first calls: many trades on noise); a threshold on
  median_return instead (redundant with p_up, and in price units that differ per symbol).

## D-024 — How the risk engine trims a book; FINRA's intraday margin rule

- **Date:** 2026-12-08 · **Status:** Decided
- **Choice:** `risk.py` applies the limits of D-003 in a fixed order, and writes a note for
  every change (read by the agent in step 6.7, D-022):
  1. **Per position:** a size above 0.15 is cut to 0.15.
  2. **Gross exposure** above 1.0: every position shrinks in the same proportion.
  3. **Net exposure** outside ±0.5: only the side in excess shrinks (the longs if net is too
     long), in the same proportion.
  - Positions Kelly does not manage (outside the universe) count in both exposures as fixed
    weights. If they alone break a limit, Kelly's side goes to 0, never past it.
  - A float tolerance (1e-9) keeps a book exactly at a limit from being trimmed by a rounding
    error.
- **Why:**
  - Proportional cuts keep the agent's relative convictions: if it wanted NVDA twice the
    size of XLE, it still is. Picking which position to cut is the agent's job, through the
    verdict of `submit_targets` (D-022): the code only knows numbers.
  - For net exposure, shrinking only the side in excess fixes it without touching the hedge.
    Shrinking both sides would lower gross exposure for nothing.
  - Plain functions with no I/O: every rule is unit-tested and the same input gives the same
    verdict, so any cycle can be replayed.
- **FINRA check (asked before this step):** the pattern-day-trader rule ($25,000 minimum, day
  trades counted) was replaced on 2026-06-04 by intraday margin standards under FINRA Rule
  4210 (Regulatory Notice 26-10); Alpaca applies them in production. A call now comes from an
  intraday margin deficit created by a customer action (a purchase, a short sale, a
  withdrawal), not from price moves, and Alpaca's pre-trade checks reject an order that would
  create one. A cash-collateralised book at most 100% gross stays far inside Reg T (50%
  initial requirement), so the rule should never bind Kelly. Two things stay open: Alpaca
  does not publish its house maintenance rate for shorts, and its pages do not say whether
  paper accounts apply the rule. A rejected order is handled like any other (D-014, step 7).
  Sources: FINRA Regulatory Notice 26-10; Alpaca, "The Intraday Margin Rule" and "FINRA Retires
  the PDT Rule" (docs.alpaca.markets, alpaca.markets/blog).
- **Alternatives:** cut only the largest positions (changes the agent's convictions more);
  refuse the whole book when a limit breaks (one wrong size would cost a whole cycle).

## D-025 — Stops per position: outside the noise, a max loss, trailing; no kill switch

- **Date:** 2026-12-08 · **Status:** Decided
- **Context:** the plan had an account-level kill switch: flatten everything and pause after
  a daily drawdown. It closes a winning position because another one lost. Losses belong to
  each position, and its stop is where they are handled.
- **Choice:**
  - **No kill switch** and no reduce-only mode at account level.
  - **Max loss per position, as a share of the position:** the initial stop is at most 5%
    from the entry price. A share of equity would make the stop too tight on a big position
    and too loose on a small one; a share of the position gives every position the same risk
    per share, whatever its size.
  - **Initial stop outside the noise:** for a long, below the forecast's 10% quantile at the
    position's horizon (the forecast's last hour, 7 hours ahead, if the horizon is longer);
    for a short, above its 90% quantile. Most normal moves over the next hours then
    stay inside the stop (see Risks for how often they do not). The agent's invalidation level is kept when it falls between that
    noise level and the max loss; otherwise the code moves it to the nearer bound. When the
    noise alone is wider than the max loss (NVDA's 21% range on 2026-12-07), the position is
    not opened: a smaller size would not change the loss per share. Nor is it when the stop
    would end up less than 0.1% from the entry price (the forecast puts almost all its
    noise on the winning side): the next tick would hit it.
  - **Trailing stop:** each position's stop is Alpaca's native `trailing_stop` order (GTC,
    whole shares), trailing by the initial stop distance. It follows the best price since
    entry and never moves back, so once the price has moved by more than that distance, the
    stop locks in a profit without closing the trade. The trail is a percentage
    (`trail_percent`, 2 decimals), not a dollar amount: the same distance at entry, and it
    keeps the same risk per share as the price moves.
  - **Around a trade** (`stops.py`): before it, the stop is cancelled on a close or a flip
    and shrunk on a reduction, so Alpaca does not hold back the shares the trade needs
    (D-021). After it, the stop is placed or resized to the position Alpaca reports, not
    the target (an IOC order can fill partly); a resized stop keeps its trail. A position
    left with no stop and no trail stops the cycle.
  - **No unprotected position after a failed trade:** a stop cannot be sold through
    (Alpaca rejects the sell, D-021). A reduction only shrinks the stop, so the shares kept
    stay covered. A close or a flip has to cancel it; if the trade then fails or fills
    partly, a new stop goes back on what is left at once, with the cancelled stop's trail.
    It trails from the price now, so part of a profit the old stop had locked in may be
    given back; the next cycle retries the close.
- **Why:**
  - A winning trade is not closed by noise (stop outside the forecast range), a losing one
    costs at most 5% of its value, and a profit, once made, is mostly kept.
  - A native trailing stop moves continuously, between cycles too; one moved by code would
    move only about 3 times a day.
- **Checked on the test paper account (2026-12-08):** Alpaca accepts a GTC trailing stop
  on a short (it tracked the lowest price and kept the stop 3% above it). Shrinking a
  resting stop with a replace (3 shares to 2), then selling the freed share, works: the
  "shrink before a reduction" rule of `stops.py` holds. A replace gives the stop a new
  order id, which execution must keep. An add under a resting stop is accepted (D-021).
- **Risks:**
  - A gap at the open can still go past any stop (D-021); the per-position cap bounds that
    loss.
  - **Noise will hit some stops.** The 10% quantile says where the price *ends* at the
    horizon; a stop fires if the price *touches* it at any time before. For a random walk,
    touching a level is about twice as likely as ending beyond it, so roughly 1 position in
    5 can be stopped out by noise alone, a little more with the trail. The 80% range is one
    choice of noise level: step 12 measures the real stop-out rate, and how often a stopped
    position later reversed, before widening it.
- **Alternatives:** the kill switch or a reduce-only mode (rejected: they punish winning
  positions for a loss elsewhere); a fixed stop at the agent's level (no protection of
  profits, and the first real calls put stops far inside the noise); a trailing stop moved
  by code at each cycle (moves too rarely).

## D-026 — No change while the market is closed; a minimum trade size, no turnover cap

- **Date:** 2026-12-08 · **Status:** Decided
- **Choice:**
  - **Market closed** (Alpaca's clock, holidays and early closes included): every position
    is kept as it is, whatever the LLM asked, and the limits do not trim it (that would be
    an order too). The limits apply again at the next cycle with the market open.
  - **Minimum trade size:** a change smaller than 0.02 of equity is skipped and the position
    kept as it is. A close (target flat, or cut to 0) always goes through. This runs before
    the limits: a trim by the limits always goes through too, however small, because it
    reduces risk. It runs again after the limits for openings and adds only: a trim can
    leave one smaller than the minimum (0.10 cut to 0.008), which adds risk for nothing.
    It is skipped unless skipping it would break the net exposure limit.
  - **No turnover cap** (a limit on how much of the book one cycle can change, planned
    before).
- **Why:**
  - Small resizes (0.10 to 0.11 every hour) each pay the spread and add nothing; a close must
    never wait.
  - The turnover cap guards against one bad answer flipping the whole book, but the
    per-position cap, the exposure limits, the max loss per position (D-025) and the
    direction check (D-023) already bound that. It would also slow every real move and need
    exemptions for closes and stops.
  - When a position is kept, its verdict takes the position's current side: the verdict is
    what Kelly will hold, and the journal keeps what the LLM asked.
- **Alternatives:** a turnover cap per cycle (rejected above); a minimum trade in dollars
  (the same thing at a fixed equity, but a share of equity scales with the account).

## D-027 — Horizon expiry: past its deadline, a position must re-qualify as if new

- **Date:** 2026-12-08 · **Status:** Decided
- **Context:** every cycle the agent restates a kept position in full, horizon included.
  If the deadline were "this decision's time + its horizon", each keep would move it, and a
  position would expire only when cycles stop running.
- **Choice:**
  - **The deadline is set when the position opens** (or flips): the start of its
    `horizon_hours`-th session hour after that cycle. Session hours, like the forecast:
    nights, weekends and holidays do not count. Keeping the position does not move it.
  - **Past the deadline, the position must re-qualify as if new:** the direction check
    treats it as an opening (D-023). It is kept only if p_up is still outside the band on
    its side (≥ 0.55 for a long, ≤ 0.45 for a short); otherwise it is closed. A position
    that re-qualifies gets a new deadline from that cycle; its trailing stop stays as it
    is, with the profit it has locked in.
  - Nothing happens while the market is closed (D-026): the check runs at the next cycle
    with the market open.
  - **A position with no thesis, or a thesis with no deadline, counts as expired.** This
    happens when Kelly asked for flat but the position stayed (the close did not fill, or
    the market was closed): the journal says flat, the broker says held. Without this rule
    such a position would never expire.
- **Why:**
  - Every position has a time limit, and staying past it takes a fresh edge, not just the
    agent saying "keep". A thesis written for 7 hours is not a reason to hold for a week.
  - No close and reopen when the edge is still there: that would pay the spread twice and
    leave the symbol unheld for a cycle.
  - It reuses the direction check: one rule for "may Kelly hold this side now".
- **Alternatives:** close at the deadline and let the agent reopen (a round trip for
  nothing); renew the deadline at every keep (fires only when Kelly is down).

## D-028 — Rolling backtest: how Timestral's forecasts are scored

- **Date:** 2026-12-08 · **Status:** Decided
- **Choice:** `backtest.py` replays the live forecast at past origins and scores it against
  what happened:
  - **Origins:** the bars at 10:00, 12:00 and 15:00 New York (the first forecast bar of the
    3 daily cycles) over the last 60 sessions: about 170 origins × 9 symbols. Each forecast
    is made exactly as live: same context (`HISTORY_DAYS` of bars, all before the origin),
    same covariates with their publication lags (D-017), same 7-bar horizon.
  - **Baselines:** random walk (the last close) and seasonal naive (the same session hour
    a day earlier) for the median; for the distribution, the last close times the
    quantiles of the symbol's past h-bar returns over the same context (empirical).
  - **Metrics**, per symbol and per step ahead: CRPS from the 21 quantiles (twice the mean
    pinball loss, in basis points of the price); MASE (absolute error divided by the
    context's mean one-bar change; the random walk's MASE is the bar to beat); coverage of
    the 80% range (share of outcomes between the 10% and 90% quantiles, should be ~0.80);
    p_up calibration at the horizon in the risk engine's bands (D-023).
- **What the metrics mean** (lower is better for both):
  - **MASE** (mean absolute scaled error) judges the median only: |actual − median|,
    divided by the symbol's typical one-hour move over the context, so symbols compare
    (a $2 miss is large on XLF, small on NVDA). Read against the random walk ("the next
    price is the last price") scored the same way: lower than it means a better guess.
  - **CRPS** (continuous ranked probability score) judges the whole range: each of the 21
    quantiles pays for the outcome landing on its wrong side (the 90% quantile pays a lot
    when the price ends above it), averaged and doubled. It rewards a range that is
    centred and narrow, but only if outcomes fall inside it: a huge range is always right
    and scores badly. For a point forecast it equals the absolute error: CRPS is the
    absolute error generalised to a range.
- **Why:**
  - CRPS scores the whole distribution, which is what Kelly uses (p_up, range width,
    stops beyond the noise, D-025); MASE alone would only judge the median.
  - The random walk is the honest baseline for prices: a forecaster that does not beat it
    adds nothing to the median. The empirical baseline is the cheapest distribution Kelly
    could use instead of Timestral.
  - Origins at the cycle hours score the forecasts Kelly would actually have traded on.
- **First results** (run of 2026-12-08, 83 origins, 747 forecasts, 390 s on a laptop CPU):
  - **Median: no better than the random walk** (MASE 1.16 vs 1.16 at step 1, 4.51 vs 4.51
    at step 7). Expected: the median stays near the last price. Seasonal naive is worse.
  - **Distribution: slightly better than the empirical baseline** (CRPS about 2% lower,
    at every step), and **the 80% range is calibrated**: 0.79 of outcomes inside it,
    0.76 to 0.84 per symbol, against 0.67 for the empirical baseline (too narrow: the
    recent weeks were more volatile than the 180-day history).
  - **p_up is not calibrated at the edge:** p_up ≥ 0.55 (mean 0.58) went up 48% of the
    time; p_up ≤ 0.45 (mean 0.43) went up 43%; no edge 41%. The market mostly fell over
    the window (43% of outcomes up), so the long band still rose more often than average,
    but much less than it claimed. Kelly's edge comes from the ranges (sizing, stops), not
    from a reliable direction.
- **Limits:** the origins overlap (a 7-bar horizon, origins 2 or 3 bars apart) and the 9
  symbols move together, so the effective sample is much smaller than 747; one 6-week
  window is one regime. Differences of a few percent in CRPS are not proven. A longer
  window (more sessions) costs about 5 s per origin.
- **Second run, on twice the window** (2026-12-11, 60 sessions from 2026-09-18 to
  2026-12-09, 173 origins, 1557 forecasts, 804 s): the window is now 60 sessions
  (`TEST_SESSIONS`), so one 6-week regime does not decide alone.
  - **The ranges hold:** 0.82 of outcomes inside the 80% range (empirical baseline 0.76);
    CRPS still about 1% below the empirical baseline; the median still ties the random
    walk (MASE 2.50 vs 2.48, all steps).
  - **p_up has no direction:** AUC 0.49 (0.50 is a coin flip), Brier 0.253 against 0.250
    for a constant 0.5. p_up ≥ 0.55 went up 47% of the time, the no-edge band 48%,
    p_up ≤ 0.45 46%: the same rate in every band. The long band's lead in the first run
    (51% against 43%) does not survive the older half (42% against 52%).
  - **No threshold does better** (long at p_up ≥ t, short at ≤ 1 − t, t from 0.50 to
    0.65): every one has a hit rate between 46% and 50% and a mean outcome at or below
    zero. Raising t only leaves fewer trades. D-023 keeps 0.55, for a reason it now
    states: limiting turnover, not an edge.
  - **Not a tech effect:** 6 of the 9 symbols are tech or hold much of it, so the same
    run was repeated, outside the code, on 13 more from other sectors (XLY, XLP, XLI,
    XLU, XLB, GLD, TLT, IWM, XOM, JPM, UNH, KO, CAT): 22 symbols, 3806 forecasts. AUC
    0.49 overall and 0.49 on the 13 alone; 0.42 to 0.54 per sector, 0.39 (XOM) to 0.60
    (IWM) per symbol, the spread chance alone gives at 173 forecasts each (about ±0.045),
    centred on 0.49. The 80% range holds in every sector (0.80 to 0.88). Kelly's universe
    stays as it is: more sectors would spread the book, not give it an edge.

## D-029 — Backend Docker image: slim Python, locked uv install, weights in a volume

- **Date:** 2026-12-08 · **Status:** Decided
- **Choice:** `backend/Dockerfile`, two stages.
  - **Base image:** `python:3.12-slim` (Debian). Same Python as `.python-version`; torch
    and pandas ship Linux wheels for it (Alpine's musl would force builds from source).
  - **Dependencies:** the build stage copies uv (pinned, 0.13.12) and runs
    `uv sync --locked --no-dev`: exactly the versions in `uv.lock`, as in CI, without the dev
    tools. Dependencies install first, alone, so changing the code does not reinstall them.
    git is installed there only, for Timestral's GitHub source.
  - **CPU-only torch:** nothing to add: `pyproject.toml` already takes torch from the
    PyTorch CPU index on Linux.
  - **Runtime stage:** only Python and the `.venv` (no uv, no git), run as a plain user
    `kelly`, not root.
  - **Timestral weights downloaded at the first forecast, not baked in:** `HF_HOME` is
    `/data/huggingface`; mount a volume there so the download (about 840 MB) happens once.
  - **Start:** `uvicorn kelly.api.app:app --host 0.0.0.0 --port 8000`. Secrets come from the
    environment (`--env-file .env`), never from the image.
- **Why:**
  - Weights in a volume keep the image smaller and the build fast, and code changes never
    ship the 840 MB again. The cost is one download at the first start on the server.
    CI's `HF_HUB_OFFLINE=1` is unaffected: CI does not build the image.
  - A non-root user limits what a bug in the app can do in the container.
- **Alternatives:** bake the weights in at build time (no download at start, but an image
  about 840 MB bigger, rebuilt with every code change); a single stage (simpler, but uv and
  git stay in the image).
- **Later (after step 8):** Docker Compose with the API, the worker and Postgres, using this
  same image.

## D-030 — Two paper accounts: one for tests, one for production

- **Date:** 2026-12-08 · **Status:** Decided
- **Choice:** two Alpaca paper accounts. The **test** account (the one used so far) takes
  the checks that place real orders (`paper_checks.py`) and the runs from a laptop. The
  **production** account belongs to the deployed Kelly only.
  - Same variable names in both environments (`ALPACA_API_KEY`, `ALPACA_SECRET_KEY`), each
    with its own `.env`: the code does not know which account it runs on.
- **Why:**
  - The production track record must come from Kelly's decisions alone. A test order, a stop
    left behind or a manual check on the same account would show up in its positions and
    its performance.
  - Kelly treats any position it did not open (outside the universe) as fixed weight: test
    positions on the production account would shrink its room.
- **Alternatives:** one account, with test orders cleaned up by hand (its history
  would still show them).

## D-031 — From the verdict to orders: whole shares, reductions first, flips in two

- **Date:** 2026-12-08 · **Status:** Decided
- **Choice** (`execution.py`, `plan_orders`):
  - **Whole shares, rounded toward zero:** approved weight × equity ÷ price, truncated. A
    position is never bigger than the risk engine approved.
  - **Reductions and closes go first,** openings and adds after. A **flip is two orders**,
    a close then an open, and the open waits for the close to fill: Alpaca refuses one
    order that crosses zero, and an order next to an opposite open market order (D-021).
  - **No short opened or grown on a symbol that is not easy to borrow.** A short already
    held may still shrink or close; a long asked to flip into such a short only closes.
  - **The minimum trade (D-026) again, in shares:** a change worth less than 0.02 of equity
    is skipped unless it closes the position. The risk engine checks it on weights; here
    it also absorbs share rounding and the price moving since the position was valued, so
    a held position does not get a one-share order every cycle.
- **Why:** the verdict is in weights; Alpaca takes whole shares (shorts, GTC stops and IOC
  orders refuse fractions). Rounding down keeps every limit true after rounding.
- **Alternatives:** rounding to the nearest share (can break a limit by one share);
  fractional shares (refused for what Kelly needs).

## D-032 — Live price check: an opening waits if the price moved a quarter of its range

- **Date:** 2026-12-08 · **Status:** Decided
- **Context:** the agent decides on the last hourly close, about 20 minutes old when the
  cycle starts at :20 (SIP bars are 15 minutes delayed on the free plan), plus a minute or
  two for the forecast and the LLM; orders go out at the live IEX quote. If the price has
  moved a lot in between, the forecast, the stop and the size were judged for a different
  trade. The next step decides on the live price instead, which shrinks this gap to the
  LLM's minute or two: the check stays as a safety net.
- **Choice** (`execution.py`, `check_prices`):
  - An **opening or add is skipped** when the live mid price has moved, either way, by
    more than **a quarter of the symbol's 80% forecast range** (`MAX_MOVE = 0.25` of
    `range_width`) since the decision. It waits for the next cycle, which decides afresh.
  - **Reductions and closes always go,** whatever the price: they lower the risk.
  - An opening with **no usable quote** (IEX shows a bid or ask of 0) is skipped too.
- **Why:**
  - A threshold in units of the symbol's own noise, like the stops (D-025): a 1% move is
    noise for NVDA and a real move for XLV.
  - A quarter of the 80% range is a move the forecast gives roughly even odds over a whole
    horizon of 7 hours, happening in 20 minutes: large enough to matter, small enough that
    ordinary drift passes.
  - Either way: a move in the trade's favour leaves less of the expected gain; against it,
    the entry is closer to the stop.
- **Alternatives:** a fixed percentage (wrong for symbols with different noise); no check
  (trades on a stale price); recomputing the stop and size at the live price (more code,
  and the agent never judged that trade).
- **To revisit:** step 12 can count how often openings are skipped and tune the share.

## D-033 — Decide on the live price, not the last close

- **Date:** 2026-12-08 · **Status:** Decided
- **Context:** a cycle runs at about :20, because SIP bars are 15 minutes delayed on the
  free plan: the last hourly close is then about 20 minutes old. Measuring the signals from
  it asks "will the price end above where it was 20 minutes ago?", and orders went out at
  a price the agent never saw (D-032).
- **Choice:**
  - The forecast still reads the closed SIP bars only: the distribution of the price 7
    session hours ahead.
  - The **signals are measured from the live price,** the mid of the real-time IEX quote:
    p_up is the chance the price ends above where it is now, median_return the move from
    now. The signals table keeps the last close next to the live price, for the journal.
  - When IEX shows no bid or no ask, the last close stands in, with a warning; execution
    skips any opening on that symbol anyway (D-032).
  - The prompt, the initial stop and the sizes switch to the live price in the next step.
- **Why:**
  - The decision is about the trade Kelly can make now. With the live price, the gap to
    the order is the LLM's minute or two, and the price check of D-032 becomes a safety
    net.
- **Alternatives:**
  - Run 1-2 minutes after each close: the SIP bar is not out until 15 minutes later.
  - Build the last bar from IEX: a single exchange, about 2-3% of the volume, so the bar
    the forecast reads last would be of a different nature from the 900 before it.
  - Real-time SIP ($99/month): not needed for an hourly horizon.

## D-034 — IOC limit price: half the spread past the quote, at least 0.05%

- **Date:** 2026-12-08 · **Status:** Decided
- **Choice** (`execution.py`, `limit_price`):
  - A buy's limit is the ask plus a buffer, a sell's the bid minus it. The **buffer is half
    the bid-ask spread, with a floor of 0.05% of the price** (`MIN_BUFFER`).
  - Rounded to the cent, away from the quote (up for a buy, down for a sell), in Decimal:
    quotes are exact cents, and float sums can land a cent off.
  - **No usable quote** (IEX shows no bid or no ask): only a close gets there, since an
    opening is skipped (D-032); it goes as a market order, because it lowers the risk.
    Since D-057 every close and reduction goes at market: the limit is for openings.
- **Why:**
  - The limit is a cap, not the price paid: Alpaca fills at the best price across
    exchanges (NBBO). The buffer only covers a quote that moved in the second between
    reading it and sending the order; what cannot fill at once is cancelled (D-016).
  - Half the spread scales with each symbol's liquidity. The floor covers the one-cent
    spreads of the most liquid symbols, where half a cent would leave no room.
- **Alternatives:** a fixed buffer in cents (too wide on cheap symbols, too tight on
  expensive ones); market orders (no cap on a fast move); a limit at the quote itself
  (misses any fill once the quote moves a cent).


## D-035 — Stop orders: wait until Alpaca confirms, fail on anything unexpected

- **Date:** 2026-12-08 · **Status:** Decided
- **Choice** (`orders.py`):
  - Every placement, resize or cancel of a trailing stop **returns only once Alpaca reports
    the final state**: resting (`new`, or `accepted` off hours) for a placement or resize,
    gone (`canceled`, `filled` or `expired`) for a cancel. The order is read once a second.
  - **Past 60 seconds the cycle stops** with an error, and a **rejected stop** stops it too:
    a position whose protection is in an unknown state must not be built on (D-014).
  - A resize is a replace, which **gives a new order id**: the stop managed next is the new
    one.
  - A cancel refused because the stop **just triggered** is fine: the stop is gone either
    way.
  - **Two trailing stops on one symbol** stop the cycle: Kelly lost track of one, and
    should not guess which one protects the position.
  - **The position is read again once the stop is freed, before the trades:** if it is no
    longer the one the decision saw, a stop triggered meanwhile (during the LLM's minute
    or two, or the cancel itself), and the planned close would open a short. The symbol's
    trades are skipped and the stop made to match what is held; the next cycle decides
    afresh.
- **Why:**
  - On paper, cancels and replaces are not instant, and an order sent while another on the
    same symbol is still pending is refused (D-021, D-025). Fills and cancels took up to a
    minute at the open.
- **Alternatives:** send and move on (the next order on the symbol would be refused); a
  shorter timeout (paper fills at the open took up to a minute); keep the stops in the
  journal only (Alpaca's view is the one that protects the position).

## D-036 — Sending a trade: Kelly's own order id, wait until it ends, one fill per order

- **Date:** 2026-12-08 · **Status:** Decided
- **Choice** (`orders.py`, `send_order`):
  - Every trade carries a **`client_order_id` built from the cycle, the symbol, the
    order's place among the symbol's orders, its side and its quantity**
    (`kelly-42-SPY-1-buy-10`). Before sending, Kelly asks Alpaca for an order under that
    id: if there is one, a cycle retried after a crash already sent it, and it is read
    back instead of sent again. Only "not found" (404) leads to sending; any other error
    stops the cycle (D-014).
  - **The side and quantity are in the id** because a retry plans again from the position
    then: once a flip's close has filled, its opening is the symbol's first order, at the
    close's old place. With the place alone, Kelly would read the close back, record its
    fill as the opening's and never send the opening. An order read back that is not the
    planned symbol, side and quantity stops the cycle.
  - IOC limit order at the price of D-034; an **IOC market order** for a close with no
    usable quote.
  - Kelly **waits until the order ends** (filled, cancelled, expired or rejected), as for
    the stops (D-035): the stop placed after a trade needs the position it left.
  - The journal gets a `TradeOrder` with **one `Fill`**, from Alpaca's filled quantity and
    average price. A rejected order is recorded like the others: the position read back
    afterwards says what happened.
  - **An order Alpaca refuses outright** (an HTTP error such as "insufficient qty" or
    "potential wash trade", its usual way to refuse), or any other error while it is sent
    (the cycle's time limit, D-038), **stops the cycle** (D-014), but only after the
    symbol's stop is made to match the position again: a stop cancelled for a
    close goes back on at once. Trades of that symbol already done this cycle are not
    returned for the journal; the broker's positions stay the truth.
  - **A trade that has not ended after 60 seconds stops the cycle** (D-014), like a stop:
    Kelly does not cancel it and carry on. Known cost: the order may still fill unrecorded,
    and a stop cancelled or shrunk before it stays so until the next cycle.
- **Why:**
  - An id Kelly chooses, the same on a retry, is what makes sending idempotent: Alpaca
    refuses a second order with the same id, and Kelly can find the first.
  - An IOC order rarely fills in several parts; each execution separately would cost
    another call per order (Alpaca's account activities) for a detail the dashboard does
    not need.
- **Alternatives:** a random id (a retry could not find the order it sent); sending first
  and reading back only on Alpaca's "id already used" error (depends on the wording of an
  error message); one `Fill` per execution (later, if the fill rate needs it).
- **Checked on the test account (2026-12-08, cycle 2):** two IOC orders, both partly
  filled (51 of 79 XLE sold short, 17 of 32 XLV bought). The position read right after
  each fill was already up to date: the stops rest at Alpaca on exactly 51 and 17 shares,
  with the trails of the stops the risk engine accepted (2.11% and 1.84%).

## D-037 — One cycle in the journal: saved as running first, decisions before orders

- **Date:** 2026-12-08 · **Status:** Decided
- **Choice** (`cycle.py`, `run_cycle`):
  - The cycle is **saved as `running` before anything else**: its id goes in the order ids
    (D-036), and a cycle that crashes stays visible in the journal.
  - **Its decisions are saved before any order is sent**: an order always has the decision
    behind it in the journal.
  - The journal holds, per cycle: the **inputs** (signals as Kelly saw them, positions,
    equity, market open, expired symbols), the **prompt**, **every submission with its
    verdict** (`llm_output`), and **one `Decision` per symbol**: what the LLM proposed (or
    the code, for a flat), the size the risk engine approved, its notes with the
    execution's notes after them (price moved, not easy to borrow), and its deadline
    (D-027).
  - **Orders go only while the market is open** and the LLM submitted a book. With nothing
    to show, the LLM is not called and the cycle records the code's flats.
  - The cycle's date is New York's, not the machine's.
- **Why:**
  - Auditing a decision means seeing what Kelly saw, what it asked, what came back and what
    the code kept, in one place (D-020).
  - Saving before sending means a crash during execution leaves a cycle that says what it
    was trying to do; the orders already sent are at Alpaca under ids that name it.
- **Alternatives:** save the whole cycle once at the end (a crash mid-execution would lose
  the decision behind orders already sent); a separate table for execution notes (one more
  table for one line of text per symbol).

## D-038 — A failed cycle is journaled; 20-minute limit by a system alarm

- **Date:** 2026-12-08 · **Status:** Decided
- **Choice** (`cycle.py`, `run_cycle`, `time_limit`):
  - **Any error ends the cycle as `failed`**, with the error in the journal and in the log,
    and `run_cycle` returns normally: the worker goes on to the next cycle (D-014). An error
    before execution sends no order; the next cycle starts afresh from the positions at
    Alpaca.
  - **Trades are journaled as they are done:** each trade goes into the cycle as soon as
    it is done, so an error on a later order keeps the earlier ones, also within one
    symbol (a flip whose close filled and whose opening was refused).
    A cycle that fails **after some orders went out** ends as `failed_after_orders`, and
    its decisions **stand as theses** like a done cycle's: the positions now follow them,
    at least in part. A thesis for a position that did not change is harmless: theses are
    read only for positions held, and a deadline is carried only for a real position
    (D-027).
  - **Time limit: 20 minutes on the whole cycle**, by a **system alarm** (`SIGALRM`): past
    it, `CycleTimeout` is raised wherever the code is blocked, and the cycle fails the same
    way. A normal cycle takes a few minutes; the next one starts an hour later.
  - `CycleTimeout` is a **`BaseException`**, like `KeyboardInterrupt`: the libraries Kelly
    calls catch `Exception`, and an HTTP client could take it for a request timeout and
    retry.
- **Why:**
  - The Alpaca SDK sets no timeout on its requests and offers no option for one: only an
    alarm interrupts a call that hangs there. It covers every call (Alpaca, Mistral, FRED)
    in about 10 lines.
- **Constraints:** the alarm works in the **main thread only**, on macOS and Linux. The
  worker is therefore a plain loop in its own process, next to the API, that runs one cycle
  after the other in its main thread. Kelly never needs two things at once: each step needs
  the previous one, and the orders are sequential on purpose (D-021).
- **A timeout during a trade puts the stop back first:** `trade_symbol` catches any
  error around its orders, `CycleTimeout` included, makes the stop match the position,
  then raises it again. After the 15:20 cycle, a stop left cancelled would stay so until
  10:20 the next day. The alarm fires once: putting the stop back has no time limit, but
  takes at most three calls.
- **Known cost:** an order may be sent and not recorded, and if the trade is still pending
  when the alarm fires, Alpaca may refuse the stop next to it: the cycle then fails on that
  refusal, and the stop comes back at the next cycle (D-036).
- **Alternatives:** one process per cycle, killed at the deadline (the strongest, but
  Timestral reloads every cycle and it is more code); a timeout per client (`timeout_ms`
  for Mistral, but Alpaca would need a private attribute patched, which an SDK update can
  break).

## D-039 — Dry run: the whole cycle but the orders, never counted as theses

- **Date:** 2026-12-08 · **Status:** Decided
- **Choice** (`cycle.py`, `run_cycle(dry_run=True)`):
  - A dry run does **everything but send the orders**: data, forecast, the LLM's decision,
    the risk engine, the journal, and the order planning with its checks (easy to borrow,
    live price). Each order that passed the checks gets a note on its symbol's decision
    (`SPY: dry run, buy 100 not sent`); no stop is touched.
  - The cycle ends as **`dry_run`**, not `done`. Theses and the recent decisions the LLM
    can read come from `done` cycles only, so a dry run's decisions, which took no
    position, never become theses or past decisions for the next cycle.
- **Why:** run Kelly without touching the account, to try a prompt change or show how
  it works, and see the exact orders it would send.
- **Cost:** a series of dry runs does not see its own past decisions: each one decides as
  if it were the first.
- **Alternatives:** a `dry_run` column on the cycle (a schema change for what the status
  already says); stopping before the order planning (the notes would not say what would
  have been sent).

## D-040 — The worker: three cycles a day at fixed New York times

- **Date:** 2026-12-08 · **Status:** Decided
- **Choice** (`worker.py`):
  - Cycles at **10:20, 12:20 and 15:20 New York time**, on trading days only, from
    Alpaca's calendar. A time at or past the close is skipped (on an early close at 13:00,
    only 10:20 and 12:20 run).
  - A **plain loop in its own process**: it loads Timestral once, sleeps until the next
    cycle, runs it in its main thread (the time limit's alarm needs it, D-038), and starts
    again. A worker started late waits for the next cycle; it does not catch up.
  - If the calendar cannot be read, the worker logs it and retries five minutes later; a
    cycle journals its own errors.
  - **Dry run is a command option** (`--dry-run`), not a setting. **`--once`** runs one
    cycle at once and stops, to test a change without waiting for the schedule; outside
    market hours that cycle plans no order (the market is closed for the risk engine).
- **Why:**
  - 10:20 is the first moment the 9:00 bar is complete in the SIP feed (15 minutes
    delayed, D-015); 15:20 leaves 40 minutes before the close for the orders; 12:20 sits
    between them. Three cycles a day is what the stops and theses were sized for (D-021,
    D-025).
  - A time past the close would decide nothing (the risk engine holds every position while
    the market is closed) and still cost an LLM call.
  - An option keeps the switch where the worker is started (the command line, or Docker's
    command), without a new setting to document.
- **Alternatives:** every hour from 10:20 to 15:20 (6 LLM calls a day for a 7-hour
  forecast horizon that moves little in an hour); a scheduling library such as APScheduler
  (runs jobs in threads, where the alarm does not work); a `DRY_RUN` environment variable
  (one more setting for the same switch).

## D-041 — Production journal on a managed Postgres (Neon); Docker for the API and worker only

- **Date:** 2026-12-08 · **Status:** Decided
- **Choice:**
  - In production the journal lives on a **managed Postgres, Neon's free plan**, reached
    through `DATABASE_URL` (`postgresql+psycopg://...?sslmode=require`) with the **psycopg**
    driver (`psycopg[binary]`: compiled, nothing to install in the image).
  - **SQLite stays the local default**: a laptop's `.env` does not set `DATABASE_URL`. The
    production URL is passed for a single command when reading the production journal
    (`DATABASE_URL=... python -m kelly.journal`), so a laptop run on the test account never
    writes into the production journal (D-030).
  - Each pooled connection is **checked before use** (`pool_pre_ping`): Neon closes idle
    connections when it suspends the database, and a dead connection would otherwise fail
    the next cycle.
  - **Docker Compose runs the API and the worker only**, from the same image (D-029); there
    is no Postgres container.
- **Why:**
  - Nothing to run or back up for the database, and the journal (Kelly's track record)
    survives the VM. It can be read from a laptop to debug.
  - The worker still needs a machine always on with about 1.5 GB of RAM for Timestral, which
    free container plans do not give: a small VM runs the image.
- **Costs:** an external dependency; the free database wakes up in a fraction of a second at
  the first query after an idle spell (three cycles a day: negligible). The free plan's
  limits are far above a journal of a few MB.
- **Alternatives:** a Postgres container next to the worker (a volume and backups to look
  after); SQLite on a VM volume (works, a single writer, but the journal goes with the VM and
  cannot be read from a laptop).

## D-042 — The VM: Lightsail in Frankfurt, 4 GB, locked down to SSH

- **Date:** 2026-12-09 · **Status:** Decided
- **Choice:**
  - An **AWS Lightsail** instance in **Frankfurt**: Ubuntu 24.04 LTS, **4 GB of RAM**, a
    static IPv4. It runs the Compose stack (D-041) with the production Alpaca account (D-030).
  - **4 GB, not 2:** a full dry-run cycle in the production image peaks at **2.0 GB** (Linux
    `VmHWM`, measured 2026-12-09), then holds 1.1 GB. 2 GB of swap covers the image build.
  - **IPv4:** the image build clones Timestral from GitHub, which has no IPv6; an IPv6-only VM
    would also depend on every API having IPv6.
  - **Locked down:** security updates applied and then daily (`unattended-upgrades`), SSH by
    key only and no root login, `ufw` denying all incoming traffic but SSH, and the Lightsail
    firewall open on port 22 only. Docker bypasses `ufw` for published ports, so the API's
    port 8000 is closed by the Lightsail firewall alone until the dashboard needs it.
  - The repository is cloned with a **read-only deploy key** that lives only on the VM.
- **Why:** Timestral needs an always-on machine with RAM that free container plans do not
  give; Mistral serves no Timestral API (checked 2026-12-09), and a third-party host would
  move the project's core and its covariates out of our hands. Lightsail is a fixed monthly
  price with the firewall and static IP built in. Frankfurt is the region of the Neon database
  (D-041): the worker talks to the journal many times a cycle, so they sit side by side; the
  latency to Alpaca in the US does not matter at three cycles a day.
- **Costs:** a few dollars a month; the VM's packages are ours to keep updated (automated).
- **Alternatives:** a 2 GB VM with swap (cheaper, but the 2.0 GB peak would swap during
  every forecast); a smaller Timestral checkpoint (would need a new calibration check);
  RDS or a Lightsail database for the journal (more set-up than Neon, D-041).

## D-043 — Deploy on merge: GitHub Actions runs a script on the VM, never during a cycle

- **Date:** 2026-12-09 · **Status:** Decided
- **Choice:**
  - When **CI passes on `main`** (a merged pull request), a Deploy workflow connects to the
    VM over SSH and runs `backend/deploy.sh` for **the commit whose CI passed**: fast-forward
    to that commit, build the image
    while the old containers run, **wait for a running cycle to end**, then
    `docker compose up -d` and remove the previous image.
  - The script asks the running worker for the last cycle in the journal: one `running` and
    started less than 25 minutes ago means busy. It waits up to 30 minutes (a cycle stops at
    20, D-038), checking every minute; an older `running` cycle was cut off and blocks
    nothing. If the check itself fails, nothing restarts.
  - GitHub holds a **key that can run `deploy.sh` and nothing else**
    (`command="...",restrict` in `authorized_keys`: no shell, no forwarding), the VM's IP
    and its host key, so the runner never connects to an unknown server.
  - Only that commit, not the latest `main`: after two quick merges, `main` may hold a
    commit whose CI has not passed. The script accepts a full sha on `main` only, and never
    moves back past a commit a newer deploy already brought.
  - One deploy at a time; a newer one queues behind the one running.
- **Why:** restarting the worker in the middle of a cycle would cut it between orders and
  stops, and leave it `running` in the journal. The `ubuntu` user can run Docker, which is
  as good as root, so a key stored at GitHub must not open a shell.
- **Costs:** SSH stays open to the internet (GitHub's runners have no fixed addresses), with
  keys only (D-042). A deploy can wait up to 30 minutes of Actions time. A cycle starting in
  the few seconds between the check and the restart would still be cut (three cycles a day:
  unlikely, and the stops at Alpaca protect the positions in the meantime).
- **Alternatives:** the VM polling `main` on a timer (no secret at GitHub and no inbound
  access, but deploys seen only in the VM's logs); deploying by hand after each merge.

## D-044 — The dashboard shows Kelly, not the account

- **Date:** 2026-12-09 · **Status:** Decided
- **Choice:**
  - The dashboard is about **Kelly's reasoning and cycles**, not a copy of Alpaca's own
    dashboard: no account details (cash, buying power, entry prices, day P&L) and no equity
    chart from Alpaca.
  - `GET /portfolio` gives the book **now**, read live from Alpaca (it moves between cycles:
    prices, triggered stops): equity, gross and net exposure next to the risk engine's
    limits (D-003), and per position its side, weight, unrealized P&L and the trailing stop
    resting at Alpaca.
  - Each position carries **the thesis Kelly holds it for**, from the journal (the last
    completed cycle, D-037): confidence, rationale, thesis, target, invalidation and when
    its horizon passes. A position no thesis explains is still shown, with none.
  - The equity over time comes later from the journal (the equity at each cycle, with the
    cycles list): Kelly's curve, marked by its decisions.
  - **The existing models are reused**, not copied: each position is the broker's
    `Position` (which only gains the unrealized P&L), its `RestingStop` and its journal
    `Decision` whole. The logic lives in `portfolio.py`; `main.py` only holds the routes.
    The API's shape follows the journal's, so there is one definition to keep; Decimal
    prices arrive as text, which the dashboard turns into numbers.
- **Why:** what a reader cannot see anywhere else is why Kelly holds what it holds and
  how each cycle decided it.
- **Alternatives:** the account's equity curve and P&L from Alpaca (already in Alpaca's
  dashboard); the book from the journal only (stale between cycles).

## D-045 — The dashboard's API types are generated from the backend's OpenAPI schema

- **Date:** 2026-12-09 · **Status:** Decided
- **Choice:**
  - The **pydantic models are the one definition** of what the API sends. FastAPI derives
    an OpenAPI schema from them; `npm run api-types` dumps it (no server needed) and
    **`openapi-typescript`** (a dev dependency) writes `frontend/src/lib/api-types.ts`,
    which is committed. `api.ts` imports its types from there.
  - **CI regenerates the file and fails if it differs** from the committed one: a model
    changed in the backend without the dashboard is caught before the merge.
  - Types only, no generated client: the three calls in `api.ts` stay hand-written (cache
    and error handling are ours).
- **Why:** hand-written TypeScript types were a copy of the models that would drift at the
  first new field, silently. Generating them costs one dev dependency and one CI step.
- **Costs:** fields with a default are optional in the generated types (`target?:`), a bit
  looser than what the API always sends; the JSON fields (`inputs`, `llm_output`) stay
  untyped (`dict[str, Any]` in the backend). The CI job needs `uv` to dump the schema.
- **Alternatives:** hand-written types (drift); a generated typed client (`openapi-fetch`,
  `orval`: more dependencies for three calls); a schema shared in a common package (zod,
  JSON Schema: a monorepo setup for no gain here).

## D-046 — The journal keeps each cycle's forecasts

- **Date:** 2026-12-09 · **Status:** Decided
- **Choice:**
  - Each cycle's `inputs` gains `forecasts`: per symbol, the **last 24 hourly closes** and,
    for each of the 7 bars ahead, its time and **7 quantiles** (0.05, 0.1, 0.25, 0.5,
    0.75, 0.9, 0.95), rounded to 4 decimals. About 20 KB a cycle, 6 MB a month.
  - Before, a cycle kept only the signals drawn from the forecast (p_up, median return,
    range width); the full forecast was computed, shown to the LLM on request, then lost.
  - `forecast_universe` keeps its return value: each forecast table carries its bar times
    and recent closes in pandas' `attrs`, and `forecast_record` turns them into the
    journal's JSON.
- **Why:** the cycle page draws Timestral's forecast as a fan, which a past cycle cannot
  recompute (Timestral runs on the VM, not when someone opens a page). And checking the
  forecasts against what happened (step 12, live calibration) needs them kept.
- **Costs:** a few MB a month in the journal. Cycles saved before this have no forecast to
  draw. Seven quantiles, not the 21 Timestral gives: enough for the 50%, 80% and 90%
  ranges; a finer calibration would need more.
- **Alternatives:** recompute the forecast when a page is opened (Timestral on the VM per
  view: too slow and costly); keep all 21 quantiles (three times the size for detail the
  charts do not show).

## D-047 — The journal keeps each cycle's LLM conversation

- **Date:** 2026-12-09 · **Status:** Decided
- **Choice:**
  - Each cycle's `llm_output` gains `transcript`: the conversation after the prompt, turn
    by turn. The agent's messages (its text, and the tool calls it makes with their
    arguments), each tool's answer (forecast tables, past decisions, the risk engine's
    verdict on a submission, a validation error), and the reminder to submit.
  - It is the loop's own `messages` list, the one sent to Mistral, not a copy: `decide`
    and `decide_book` take it as an optional argument (their return values do not change),
    and `transcript` turns it into Mistral's JSON, without the system prompt (in the code)
    and the cycle's prompt (already journaled). A cycle that does not call the LLM keeps
    no transcript.
  - **A decision that fails keeps its conversation too** (Mistral never submits, too many
    rounds, the time limit): the prompt and the transcript so far go into the journal
    with the error. That is when they help most.
  - Mistral's format is kept as it is: the agent's thinking stays apart from its text, and
    the tool arguments are JSON text. The dashboard reads it.
- **Why:** the dashboard shows each cycle's whole loop, as an LLM thinks, calls tools and
  answers the verdicts. Before, only the submissions and verdicts were kept: how the
  agent got there (which forecasts it read, what it wrote, a rejected submission) was lost.
  It also helps debugging: the first real transcript shows a submission rejected for a
  "null" written as a string.
- **Costs:** 25 to 35 KB a cycle (measured, mostly the forecast tables the tools return),
  some 3 MB a month. Cycles saved before this have no transcript.
- **Alternatives:** keep only the agent's text and the tool names (smaller, but the page
  could not show what the agent read); log the conversation to a file on the VM (not
  readable by the dashboard).


## D-048 — A flat target's thesis, levels and horizon are dropped, not refused

- **Date:** 2026-12-09 · **Status:** Decided
- **Choice:**
  - When the agent's answer is read, a **flat** target's thesis, invalidation, target and
    horizon are set to none, whatever it wrote there. Before, any of them refused the
    whole submission. A flat with a size above 0 is still refused: it is ambiguous.
  - In those four fields, the text `"null"`, `"none"` or `""` means none, on a long or
    short too: a long without its stop is then refused with the plain message ("needs an
    invalidation level"), not a number-parsing error.
  - The system prompt says it once: a flat target leaves these null, as JSON null.
- **Why:** the journal's conversations (D-047) showed the first `submit_targets` refused
  in most cycles. In Mistral's strict mode the agent fills every key, and on flat targets
  it often writes `"null"` as text, or a thesis: pydantic reads that as a thesis, and the
  flat was refused. Each refusal costs a Mistral round trip (time and tokens) for nothing:
  a flat closes the position, and nothing downstream (risk engine, orders, the theses Kelly
  holds) reads its thesis or levels. Its rationale is kept.
- **Costs:** whatever the agent wrote as a flat's thesis is lost; the rationale says why it
  closed. Validation accepts more than the schema promises, so the schema alone no longer
  says what is valid.
- **Alternatives:** the prompt alone (reduces the errors, does not guarantee the first
  submission passes); separate schemas for flat and long/short targets (a `oneOf` Mistral's
  strict mode handles poorly, and a bigger change than the problem).

## D-049 — The dashboard on Vercel, the API behind HTTPS and a token

- **Date:** 2026-12-09 · **Status:** Decided
- **Choice:**
  - The dashboard (Next.js) runs on **Vercel**; it calls the API from its server only, so
    the API needs one caller, never the visitors' browsers.
  - On the VM, **Caddy** stands in front of the API: HTTPS with a Let's Encrypt
    certificate, renewed by itself, relayed to the API over Compose's network. Only port
    443 opens in Lightsail's firewall (the certificate is checked over TLS on 443); the
    API's port 8000 is no longer published.
  - The name: `KELLY_API_HOST`. Without a domain of our own, the VM's IP as an
    **sslip.io** name (`63-188-221-124.sslip.io`), a free DNS that answers that IP.
  - A **token**: with `KELLY_API_TOKEN` set, every call but `/health` must carry
    `Authorization: Bearer <token>`, compared in constant time. The dashboard sends it from
    its server (no `NEXT_PUBLIC_` prefix: it never reaches a browser). Unset on a laptop.
- **Why:** Vercel handles the frontend's cache, builds and HTTPS with no server to run
  (the reason we chose it over serving the dashboard from the VM). The API holds the
  account's book: on the internet, it must be encrypted and closed to anyone else.
- **Costs:** a third container (Caddy, a few MB of RAM); the API's door is a single shared
  token, to rotate by hand on both sides; sslip.io is a third party the name depends on
  (a domain of our own removes it). The dashboard itself is public, read-only.
- **Alternatives:** the dashboard on the VM next to the API (no cross-site call, but we
  run the frontend's server, cache and HTTPS ourselves); Vercel's outgoing IPs allowed in
  the firewall (they are not fixed on the free plan); a tunnel (Cloudflare, Tailscale:
  one more account and agent for the same result).

## D-050 — The risk engine's notes in plain words, translated by the dashboard

- **Date:** 2026-12-09 · **Status:** Decided
- **Choice:**
  - The journal keeps the risk engine's notes as the backend writes them, terse for logs
    ("kept at +0.0546: change below 0.02"). The dashboard turns each into a sentence for a
    visitor ("Kept at long 5.5%: the change was under 2 points, too small to trade"), in
    `frontend/src/lib/riskNotes.ts`. A note in a format it does not know is shown as
    written.
  - The dashboard's first tests: **Node's own test runner** (`node --test`, which reads
    TypeScript since Node 22), run by `npm test` and in CI. No new dependency.
- **Why:** the notes are the risk engine's reasons, the part of a decision a reader
  questions first; as written, they read as code. Translating them on display covers the
  cycles already in the journal, with nothing to migrate.
- **Costs:** the note formats live in the backend and their reading in the frontend: a
  format changed in the backend falls back to its raw text until `riskNotes.ts` follows.
  The tests import `riskNotes.ts` with its extension, as Node needs: `tsconfig.json`
  allows it.
- **Alternatives:** the API sends a plain sentence with each note, tested with pytest next
  to the code that writes them (one place for both, but the API schema and generated
  types change); Vitest (more familiar, one more dependency).

## D-051 — Live calibration: the forecasts Kelly saw, against what happened

- **Date:** 2026-12-09 · **Status:** Decided
- **Choice:** `calibration.py` reads every cycle that kept its forecasts (D-046), dry runs
  included, fetches the closes of the bars they forecast, and scores each point (cycle,
  symbol, hour ahead) whose bar has closed:
  - coverage of the 50%, 80% and 90% ranges (q25–q75, q10–q90, q05–q95);
  - CRPS from the 7 kept quantiles, and the median's absolute error next to the random
    walk's (the last close), in basis points of the last close;
  - p_up in the risk engine's bands, at the horizon, against how often the price ended
    above the live price the signals used (D-033).
  Tables per hour ahead and per symbol, printed like the backtest's. Run by hand:
  `uv run python -m kelly.evaluation.calibration`, with DATABASE_URL pointing at the journal.
  The API (`/evaluation`, and the actual closes on a cycle's fans) keeps each close it
  fetched for as long as it runs: a closed bar does not change, so the public pages ask
  Alpaca once per bar, not once per visit, and leave the worker's rate limit (same key)
  alone.
- **Why:** the backtest (D-028) replays Timestral on the past; this checks the forecasts
  Kelly actually traded on, with no replay to get wrong. Same metrics as the backtest, so
  the two read side by side.
- **Costs and limits:** only 7 of the 21 quantiles are kept, so the CRPS is coarser than
  the backtest's (compare it with itself over time, not with D-028's numbers). Until the
  journal holds many cycles, the sample is tiny and the points overlap (a cycle's 7 hours,
  9 correlated symbols): a few days say little. First local run (4 dry-run cycles, 81
  points with a known close): ranges too narrow at one hour ahead (0.69 inside the 80%
  range), median no better than the random walk, no point yet at the 7-hour horizon.
- **Alternatives:** replay the backtest on the recent days (re-forecasts, does not check
  what was really seen); store the scores in the journal at each cycle (one more table
  and a write in the cycle, for numbers a script computes in seconds).

## D-052 — Rationale check: the numbers Kelly cites, looked up in what it saw

- **Date:** 2026-12-09 · **Status:** Decided
- **Choice:** `rationale_check.py` takes every decision the LLM wrote and looks up each
  decimal number of its rationale and thesis in what Kelly saw that cycle: the system
  prompt, the cycle's prompt and every tool result of its conversation (D-047), the risk
  engine's verdicts included. A number is supported when a given number rounds to it
  (0.4348 from 0.43477), sign aside: "0.0019 below the price" cites a median_return of
  -0.0019, and a Unicode minus (−0.0019) is read as no sign. It prints the share found and, for each number not found, the
  cycle, the symbol and the sentence around it. Run by hand:
  `uv run python -m kelly.evaluation.rationale_check`.
  - Not checked: integers (hours, counts: a match would be a coincidence), percentages
    (Kelly computes them), quantile labels (q0.10), Kelly's own outputs in the same
    decision (size, confidence, invalidation, target) and rationales written by code.
- **Why:** the prompt asks Kelly to cite its numbers exactly as given. A number found
  nowhere is either a computation (to read: is it right?) or an invention. This is the
  direct answer to "does the LLM make numbers up?", on the real decisions.
- **First local run** (2 cycles with a conversation, 138 cited numbers): 96.4% found.
  The 5 not found are all computations, e.g. "Target ~721.29*1.0048 = 724.75": 1.0048 is
  1 + a median_return of 0.0048. None was invented.
- **Limits:** a number found somewhere is not proof it was used for the right symbol (a
  coincidence among hundreds of given numbers is possible, mostly for short numbers like
  0.05); a computation is flagged but not verified. The check reads text, so a
  rationale's wording can hide a number (written as words) from it.
- **Alternatives:** match each number to its symbol's own inputs only (stricter, but the
  rationale compares symbols, so cross-symbol citations are legitimate); ask an LLM to
  judge the rationale (costly, and itself unverified).

## D-053 — Exposure-adjusted return: Kelly against SPY at its own net exposure

- **Date:** 2026-12-10 · **Status:** Decided
- **Choice:** `benchmark.py` cuts the journal's traded cycles (done or failed after
  orders; dry runs change nothing on the account) into segments, from one cycle to the
  next. Per segment:
  - **Kelly:** the account's equity at the next cycle over its equity at this one, minus 1;
  - **benchmark:** the net exposure Kelly held just after this cycle's trades times SPY's
    return between the two cycles' live prices. That exposure is the market value of the
    positions the cycle found (negative for a short), plus each fill at its price (a buy
    adds, a sell takes away), over the equity: what the account held, not what the risk
    engine approved. An opening skipped at execution, a dry run's orders or an order that
    filled only partly count for what filled;
  - **SPY** held at 100%, for reference.
  Returns compound over the segments; the gap Kelly − benchmark is what its picks and
  sides added. Everything comes from the journal (equity and SPY's live price are in each
  cycle's inputs): no data is fetched. Run by hand: `uv run python -m kelly.evaluation.benchmark`.
- **Why:** a book net long in a rising market gains without skill, and Kelly's net
  exposure moves from cycle to cycle. Comparing with SPY at 100% would reward or punish
  the exposure, not the choices; holding SPY at Kelly's own exposure keeps the market's
  share out of the gap.
- **Limits:**
  - **Noise:** over a few days, a gap of a few tenths of a percent says nothing; it is
    printed with that warning.
  - **Beta:** SPY stands for the market, but QQQ, XLK or NVDA move more than SPY. Part of
    the gap can be that extra market move, not skill.
  - **Stops between cycles:** a stop that triggers lowers Kelly's exposure at once; the
    benchmark used to keep the exposure until the next cycle read the book again. Since
    D-055 the journal has each stop fill with its time and the benchmark cuts the segment
    there; what is left is the hour SPY's price is read at (the close of the stop's bar).
  - The first local run had no traded cycle (only dry runs): the real numbers come from
    the production journal.
- **Alternatives:** regress Kelly's returns on SPY's (a measured beta, but not with a
  few dozen segments); a benchmark per symbol, each position against its own ETF (closer,
  but a cross-asset book has no single "own" benchmark).

## D-054 — The signals give the median forecast price; Kelly reads its target from it

- **Date:** 2026-12-10 · **Status:** Decided
- **Choice:** each symbol's signals gain `median_price`, the median forecast price at the
  horizon, next to `median_return`. The prompt asks Kelly to take its target from the
  forecast's prices (median_price, or a quantile from the forecast tool) as given, not to
  compute it from median_return and last_close. `compute_signals` names its reference
  `price` (the live price in a cycle, D-033) and its comments no longer say "last close".
- **Why:** the rationale check (D-052) flagged 5 numbers of cycle 5, all target
  computations: Kelly multiplied **last_close** by 1 + median_return, which is measured
  from the **live price**. Its targets sat 0.2% to 0.9% above Timestral's actual median
  (SPY: 724.75 for a forecast median of 721.18), about the whole expected move. In cycle
  6, it read quantiles instead: the method varied. Giving the price removes the
  computation and its wrong base.
- **Costs:** one more column in the signals table of every prompt. The target still has
  no mechanical effect (the stop comes from the invalidation level); it is shown in the
  dashboard and in the thesis Kelly reads at the next cycles.
- **Alternatives:** only reword the prompt (still a computation left to the LLM); drop
  last_close from the table (it explains the live price's distance from the bars).

## D-055 — Stops that fill between cycles: journaled, and the benchmark cut at them

- **Date:** 2026-12-10 · **Status:** Decided
- **Context:** each position's trailing stop rests at Alpaca and can fill at any time
  (D-021, D-025). The journal only saw it through the next cycle's positions, so the
  exposure-adjusted benchmark (D-053) kept Kelly's old exposure until then.
- **Choice:**
  - **Journal:** each cycle, just after it reads the positions, reads the closed orders of
    each symbol of the universe at Alpaca and keeps the `trailing_stop` ones that filled,
    in full or in part (one cancelled or replaced after a partial fill, by a cycle closing
    or resizing the position, counts for the shares it sold). Closed orders only: what
    they filled is final. Each one not journaled yet is saved as an order of that cycle,
    with one fill (time of its last fill, quantity, average price; when it closed if
    Alpaca gives no fill time) and `client_order_id` `stop-<Alpaca id>` (Kelly's own trades
    start with `kelly-`, D-036). The unique id makes it idempotent: a stop already
    journaled is not saved again. A dry run journals stops too: they happened. A stop
    does not count as an order sent: a cycle that fails before trading stays `failed`.
    The cycle also records when it read the book (`inputs.book_read_at`). A failed read
    is logged and the cycle goes on: it is bookkeeping, and the next cycle reads the
    stops again (50 closed orders back per symbol).
  - **Benchmark:** between two traded cycles, Kelly holds `net_exposure` (the positions
    read, plus its own trades' fills; not the stops the cycle journaled, already out of
    those positions) from the first cycle's book read to the next one's. At each stop
    filled in between, the segment is cut and the exposure counted again **in shares**:
    the book after the cycle's trades, less the shares each stop sold (plus those it
    bought back on a short), each symbol at its price then, over the equity then (the
    cash, moved by the stops' fills, plus those shares at those prices). A full stop
    leaves no share and no exposure, whatever its fill price; a partial one leaves the
    rest at the current price. A price "then" is the close of the hourly bar the stop
    filled in, or the next cycle's live price if that bar has not closed yet. The
    benchmark compounds SPY's return over each piece. Each segment counts its stops.
- **Why:**
  - **One request per symbol, filtered on the fill time in code:** Alpaca's `after`
    filter is on the time an order was submitted, not filled. A GTC stop placed days ago
    and filled since would be missed by "after the previous cycle". On its own symbol a
    stop is the latest order (each trade there cancels or replaces it first, D-025), so
    the last 50 closed orders hold it. 9 short requests per cycle.
  - **The book read time, not the cycle's start:** the positions are read a few minutes
    after the start (the forecasts come first). A stop filled in those minutes is already
    out of the positions and must not be taken off a second time.
- **Limits:**
  - Between two stops (and before the first one) the exposure is held as a fraction,
    as in D-053: it is counted again at each stop, not at every price move.
  - The close of the stop's bar is up to an hour after the fill.
  - **A stop filled in several parts** is journaled as one fill at its last fill's time.
    If a cycle read the positions between two of its parts, the shares sold before are
    already out of those positions and are taken off once more from that time. Rare
    (the parts of one market order are seconds apart); exact times would need Alpaca's
    account activities, one record per execution.
  - Stops that filled before this change are journaled on the first cycle after it, up
    to 50 closed orders back per symbol.

## D-056 — A failed call is tried again; a failed cycle is logged, not alerted

- **Date:** 2026-12-10 · **Status:** Decided
- **Choice:**
  - **Mistral:** its SDK retries nothing unless asked. The worker's client gets a
    `RetryConfig`: a 429 (rate limit), a 500/502/503/504 or a lost connection is tried
    again after 1, 2, 4... seconds (at most 30 s apart), for up to 2 minutes per call.
    After that the cycle fails as before (D-038).
  - **Alpaca:** left as its SDK does it (3 tries, 3 s apart, on 429 and 504 only). Its
    clients take no other retry setting; changing it would mean writing to a private
    attribute.
  - **A cycle that fails before sending any order** (`failed`, not `failed_after_orders`)
    runs again once, as a new cycle, 5 minutes later, if Alpaca's clock says the market
    stays open 30 minutes more (about what the 15:20 cycle has for its orders). A rerun
    that fails too is not run again: the next cycle comes at its usual time.
  - **No alert for now:** a failed cycle is an error in the worker's log (`docker compose
    logs worker`) and a `failed` cycle in the journal and on the dashboard.
- **Why:** a chat call changes nothing on Mistral's side, so trying it again is safe; a
  passing 429 or 503 should not cost one of the day's three cycles. Two minutes stay well
  inside the cycle's 20-minute limit, which still holds. Alerts were judged not worth
  their set-up for a paper run watched on the dashboard.
  - **Rerun only before any order:** such a cycle changed nothing at Alpaca, so running it
    again from scratch is safe. After an order, the positions already follow part of its
    decisions (D-038): a rerun would decide again on top of them. "No order" is checked
    twice: no trade in the journal (each trade is journaled as soon as it is done), and
    none at Alpaca with the cycle's ids (`kelly-<cycle_id>-`): an order sent just before
    the time limit fired is journaled then, with its fill. If Alpaca cannot be asked, the
    journal decides. A rerun ends at the latest 45 minutes after its cycle's start
    (20 + 5 + 20), well before the next cycle, at least two hours later.
- **To add a real alert later:**
  - **On a failure:** where the worker logs `cycle %s failed` (`run_cycle`) and `could not
    schedule the next cycle` (`main`), POST a short message to a webhook whose URL is in
    an environment variable (a Slack or Discord webhook, or `https://ntfy.sh/<secret
    topic>` for a phone notification without an account). `httpx`, already installed
    with Mistral's SDK, is enough; skip the POST when the variable is unset.
  - **On silence:** a crashed or stopped worker logs nothing. A dead man's switch
    (healthchecks.io, free) catches it: the worker pings its URL after each cycle, and the
    service alerts when no ping came in the expected time (one cycle missed, about 3
    hours on a trading day).
- **Alternatives:** the `tenacity` library around each call (a new dependency, for what
  the SDK already does); retrying the whole cycle only (a passing error would redo the
  forecasts and the whole decision, 5 minutes later).

## D-057 — Trades as DAY orders: closes at market, openings at a capped limit

- **Date:** 2026-12-10 · **Status:** Decided
- **Choice** (`orders.py`, `trade_symbol`, `send_order`):
  - A **close or a reduction** (a planned order that does not open) goes as a **market
    order, time in force DAY**, whatever the quote.
  - An **opening** goes as a **limit order, time in force DAY**, at the same capped price
    as before (D-034); the price check stays (D-032).
  - Kelly waits until the order ends, as for any trade (60 s, D-036). A DAY order still
    open then is **cancelled**, and what filled before is journaled: no order stays open
    to fill after the stop is set.
- **Why:**
  - **Measured on the production journal (2026-12-10):** 19 of Kelly's 30 orders filled
    only partly, none not at all. Alpaca's paper account fills part of an order at random
    and fills the rest later if the order is still open; an IOC order cancels that rest at
    once. A flat decision then left shares held, with a stop and no thesis.
  - **Tested on the test account (2026-12-11, 100 XLF, 9:50 New York):** the IOC limit
    filled 51/100 and cancelled the rest after 1.1 s; the DAY limit at the same cap filled
    100/100 in 4.3 s, in two pieces; DAY market orders filled whole within 5 s. At the
    open (9:31) every order took about 30 s, inside the 60 s wait; cycles run at about
    :20 past the hour.
  - Getting out matters more than the price: Kelly trades liquid ETFs and large caps in
    the session, where a market order costs about half a spread. Getting out at once is
    what a close or a reduction is for, as D-034 already decided with no quote.
  - **DAY, not IOC:** an IOC market order would also cancel what Alpaca did not fill at
    once.
- **Alternatives:** openings at market too (no price cap: D-032 and D-034 would go);
  IOC limits sent again for the rest (each attempt can fill partly
  again: at 63% per attempt, a quarter of closes would still end short after three);
  a market order only for what an IOC limit left (two orders where one does).

## D-058 — News as two past covariates: sentiment against the usual tone, and attention

- **Date:** 2026-12-11 · **Status:** Decided
- **Choice:** `data/news_covariates.py` turns a symbol's scored articles (D-002) into two
  past covariates per hourly bar, for Timestral:
  - **`news_sentiment`:** each article counts as its relevance × (its sentiment − the
    mean sentiment of the symbol's earlier articles), summed in its bar.
  - **`news_attention`:** log(1 + articles).
  - Both **fade by half every session** (7 bars), counted in bars, so a night does not
    fade them.
  - An article belongs to the **first bar that closes after it was published**: news of
    the night lands on the next session's first bar, and an article at 15:00 sharp
    misses the bar that closed then. No bar sees an article before it came out.
- **Why:**
  - **Centred on the symbol's own past.** Mistral's scores lean positive, and by symbol
    (NVDA about +0.5, JPM +0.15 on 3,400 articles): a raw sentiment would mostly measure
    how much a stock is in the news, which `news_attention` already says. Only the
    earlier articles set the mean, so no bar uses a later score. Over the last 180 days
    the centred sentiment averages between −0.44 (NVDA) and +0.26 (WMT).
  - **Relevance as a weight:** an article mostly about something else counts less.
  - **A sum that fades,** not a mean over a window: a run of bad news weighs more than
    one, and a news is not dropped at once when a window passes it.
  - **Attention apart from sentiment:** busy hours may move a stock more, whatever the
    tone; the ablation can tell the two apart.
- **Limits:**
  - Alpaca's news start on **2026-04-29**. Live, the 180-day context is covered; in the
    backtest, the first origins' context begins about six weeks earlier, with both
    covariates at 0 there. The same context goes into both arms of the ablation.
  - The ETFs get no news: their covariates are always 0 (D-063).
  - The half-life of one session is a guess, not tuned: tuning it on the backtest would
    fit the noise of one window.
- **Alternatives:** the mean sentiment of the last 24 hours (a hard cut, and the
  positive lean stays); sentiment as scored, uncentred (measures volume more than tone);
  one covariate only (sentiment × attention: the ablation could not tell which one helps).

## D-059 — News ablation: the rule to adopt news, set before running it

- **Date:** 2026-12-11 · **Status:** Decided
- **Choice:** `evaluation/news_ablation.py` runs the backtest of D-028 three times on the
  6 stocks with news (the ETFs have none, D-063), same 60 sessions, same origins, same
  context and covariates, and only the news changing:
  - **base:** as live today, no news;
  - **news:** plus the two covariates of D-058, computed at each origin from the context
    only, exactly as live would;
  - **placebo:** the same news, **six weeks late** (each article dated 42 days after it
    came out): the same series and distribution, at the wrong time, and still only past
    information. If the placebo helps as much as the news, the gain is not the news.
  - Scores per (origin, symbol, step ahead), paired across the three runs. Uncertainty by
    a **bootstrap by day**: the days are drawn with replacement (2,000 times), each with
    all its origins, symbols and steps, since these move together within a day.
- **The rule, fixed before the first run.** News go into the live forecast only if all
  three hold:
  1. **CRPS improves beyond noise:** the mean of (CRPS news − CRPS base) is below 0,
     and so is the upper end of its 95% bootstrap interval.
  2. **The ranges stay calibrated:** the 80% range's coverage with news is within 0.02
     of the base's.
  3. **The placebo does not explain it:** the placebo's 95% interval for the same
     difference contains 0.
  Otherwise the news stay out of the forecast, and the result is reported as it is, like
  p_up's (D-028). Reported but not in the rule: MASE, p_up's AUC, and the same
  differences on the origins with the most news (top quarter of `news_attention`).
- **Why a rule first:** with 3 variants, 6 symbols and several metrics, some difference
  will look good by chance. Writing the bar before seeing the numbers keeps the choice
  honest; CRPS is the score that judges what Kelly uses (the whole range, D-025).
- **First run** (2026-12-11, 60 sessions from 2026-09-18, 173 origins, 1,038 forecasts per
  variant, 58 days, 28 minutes): **the rule says no; the news stay out of the forecast.**

  | | CRPS (bps) | 80% coverage | MASE | p_up AUC |
  |---|---|---|---|---|
  | base | 75.00 | 0.831 | 2.265 | 0.513 |
  | news | 74.68 | 0.827 | 2.259 | 0.517 |
  | placebo (6 weeks late) | 74.56 | 0.827 | 2.259 | 0.513 |

  1. CRPS improves beyond noise: news − base = −0.32 bps, interval [−0.66, −0.04]. Passed.
  2. Coverage moves by 0.004. Passed.
  3. **The placebo does as well:** placebo − base = −0.44 bps, interval [−1.07, −0.02],
     and news − placebo = +0.12 bps, interval [−0.17, +0.52]. Failed: news six weeks late
     help as much as news on time, so the gain (0.4% of the CRPS) comes from Timestral
     having one more covariate of that shape, not from what the news say when they say
     it. The same on 5 of the 6 stocks (NVDA most: −1.28 with news, −1.65 late).
  - p_up still has no direction with news (AUC 0.517).
  - Busiest quarter of origins (top `news_attention`): news − base −0.60 bps, interval
    [−1.45, +0.04]; placebo −0.32 [−0.91, +0.21]. A lean the same way, within the noise.
  - The news step is still built and tested (fetch, scores, covariates), and the rule can
    be run again on more sessions or a new prompt version: `python -m
    kelly.evaluation.news_ablation`.
- **Diagnostic: is the placebo a real placebo?** (2026-12-11, same run plus a fourth
  variant, 38 minutes; not in the rule, which stays as it is.) Six weeks late, the news
  still say how much each stock is in the news, a slow level that could track its
  volatility. So a **noise** variant: the same articles and scores, each at a random time
  between the first and last article of its stock (fixed seed).
  - **Noise helps as much:** noise − base = −0.31 bps, interval [−0.82, +0.08]; news −
    noise = −0.01 [−0.39, +0.37]; placebo − noise = −0.13 [−0.42, +0.15]. On time, late
    or at random, the news covariates do the same.
  - So the 0.3–0.4 bps gain is Timestral's response to **one more covariate of this
    shape**, not information in the news, not even their slow level. The rule's no
    stands, now explained.
  - Timestral is deterministic: base, news and placebo scored exactly as in the first
    run (largest difference 0.0).

## D-060 — Earnings dates from the SEC, as the session the price reacts in

- **Date:** 2026-12-11 · **Status:** Decided
- **Choice:** `data/calendar.py` keeps, per stock, the sessions its price reacts to its
  earnings (`EARNINGS_REACTIONS`, 49 from January 2025 to November 2026). They come from
  each 8-K with item 2.02 ("Results of Operations") at the SEC, printed by
  `scripts/earnings_dates.py`, and are copied by hand like the FOMC dates (D-018). Results
  before the open move that day's session; results after the close, the next one.
- **Why:**
  - Earnings move a stock more than any other scheduled event, and their dates are known
    months ahead: a known-future covariate, the case where ranges matter most (D-025).
  - **The SEC, not the news:** the 8-K is the official record, filed minutes after the
    release, and its acceptance time says before the open or after the close. The news
    feed misdates results (an article on NVIDIA's results dated two months early).
  - **The acceptance time is in UTC**, though the SEC's format looks local: Apple's
    results read 21:30 in winter and 20:30 in summer, 16:30 in New York both times. Read
    in New York time, JPM (about 6:30), LLY (7:05) and WMT (6:58) release before the
    open; AAPL (16:30), MSFT (16:05) and NVDA (16:20) after the close.
  - **Hand-kept,** so a cycle never calls the SEC (one failure point less), and the SEC
    asks every automated client for a contact address: the script reads it from
    `SEC_USER_AGENT`, never from the repository.
- **Limits:**
  - The list ends in November 2026; the next releases come from mid-January 2027. Run
    the script again to extend it.
  - LLY's 2025-01-14 filing is a revenue pre-announcement at 9:05, not a quarterly
    release: kept, it moved the price the same way.
  - A reaction session on a market holiday is not checked by the script (none in the 49).
- **Update 2026-12-11 (Decided): in the live forecast before the ablation.** The
  pipeline passes each symbol, so Timestral gets `earnings_day` live too, chosen without
  waiting for the ablation. Until mid-January 2027 the flag is 0 for every symbol, but
  one more column, even at 0, can move the quantiles a little (the news ablation saw any
  covariate of that shape shift CRPS, D-059). The ablation measures the flag; if it fails
  its rule, the flag comes out of the pipeline.
  *Then: only the 6 stocks get the column.* With it at 0, SPY's p_up moved from 0.545 to
  0.526 on the same bars, for nothing: an ETF now gets no `earnings_day` column, so its
  forecast is exactly as before.

## D-061 — Earnings ablation: the rule to keep the flag, set before the run

- **Date:** 2026-12-11 · **Status:** Decided
- **Choice:** `evaluation/earnings_ablation.py` runs the backtest three times on the 6
  stocks, over the last 250 sessions, one origin a day at 15:00 New York:
  - **base:** no `earnings_day` column;
  - **flag:** the flag on the reaction sessions (D-060);
  - **placebo:** the flag two weeks late (same weekday, wrong session), forecast only
    near real earnings, the only place the rule looks at it.

  A forecast is **near earnings** when its 7 bars ahead reach a reaction session of its
  stock. Differences are paired by (origin, symbol, step), with a 95% interval from a
  bootstrap by day. **The flag stays live only if all three hold:**
  1. **It helps near earnings:** flag − base CRPS near earnings, interval entirely below 0.
  2. **No harm elsewhere:** flag − base CRPS over all forecasts, interval not entirely
     above 0.
  3. **The placebo does not explain it:** placebo − base near earnings, interval
     containing 0.

  Otherwise the flag comes out of the pipeline (D-060). Reported, outside the rule: the
  coverage of the 80% range near earnings.
- **Why:**
  - **One origin a day, at 15:00:** its bars ahead run through the night into the next
    session, where results after the close land; the 10:00 and 12:00 origins of the same
    day overlap it and add little, since the bootstrap draws whole days anyway. It cuts
    the run from about 2 hours to about 30 minutes.
  - **A placebo:** the news ablation (D-059) showed a new column moves Timestral's
    quantiles whatever it holds; a gain the misplaced flag also gets is not the dates.
- **Limits:** about 24 releases, so about 70 forecasts near earnings over about 24 days:
  the interval will be wide, and a "no" will often mean "not shown", not "useless".
- **Result (2026-12-11): the flag comes out of the live forecast.** 1,476 forecasts over
  246 days, 48 of them near earnings, covering 24 releases.

  | CRPS (bps) | base | flag | flag − base, 95% interval |
  |---|---|---|---|
  | near earnings | 246.1 | 245.3 | −0.8 [−25.3, +19.5] |
  | all forecasts | 86.9 | 87.4 | +0.5 [−0.4, +1.4] |

  The placebo near earnings: +0.05 [−0.37, +0.60]. Rule: it does not help near
  earnings (1 fails), no harm elsewhere (2 holds), the placebo does nothing (3 holds).
  - **What it shows:** near earnings Timestral's error is three times its usual, and its
    80% range holds the price only half the time (coverage 0.49 base, 0.53 flag). The
    flag barely changes that: with about two releases in its 180-day context, Timestral
    cannot learn what the flag means.
  - **What stays:** the dates (D-060) and the backtest's `earnings` parameter, for a
    later use outside Timestral, e.g. the risk engine shrinking or closing a position
    held into its stock's results.
- **Update 2026-12-11 (Decided): moved to `kelly/experiments/earnings/`** (D-062, with
  the news): the dates and the flag (`dates.py`, out of `data/calendar.py`, which is back
  as before), the SEC script (`sec.py`, from `scripts/earnings_dates.py`) and the
  ablation (`ablation.py`, from `evaluation/`). The backtest's `earnings` parameter
  becomes a generic `extra_known(symbol, bars)`, off by default, as `extra_past` is for
  the news. The SEC script now runs as `python -m kelly.experiments.earnings.sec`.
## D-062 — Experiments apart from the code Kelly runs

- **Date:** 2026-12-11 · **Status:** Decided
- **Choice:** code that measures an idea without being used live lives in
  `kelly/experiments/` (and its tests in `tests/experiments/`), one package per
  experiment. The news one (D-058, D-059) moved there: `data/news.py` →
  `experiments/news/fetch.py`, `data/news_scores.py` → `scores.py`,
  `data/news_covariates.py` → `covariates.py`, `evaluation/news_ablation.py` →
  `ablation.py`, `scripts/news_coverage.py` → `coverage.py`, and the `news_score` table
  with its queries from the journal → `store.py`. The paths in D-002, D-058 and D-059 are
  the old ones.
- **Why:**
  - **What runs live is what a reader of `kelly/` sees.** A rejected experiment in
    `data/` or `journal/` looks like part of Kelly; in `experiments/` it reads as what it
    is, kept so it can be rerun and checked.
  - **Enforced, not by convention:** a test fails if any module outside
    `kelly/experiments/` imports it, so no cycle can run an experiment's code.
  - **No experiment table in production:** `news_score` has its own SQLModel metadata.
    `make_engine` (every cycle, the API) creates only the journal's tables; only
    `make_store`, run by the experiment, creates `news_score`, in the database it is
    pointed at (the local one).
- **What stays shared:** `evaluation/backtest.py`, the documented evaluation, keeps a
  generic `extra_past` hook (off by default) that the news ablation uses; it knows
  nothing of news.

## D-063 — JPM, LLY and WMT join the universe

- **Date:** 2026-12-11 · **Status:** Decided
- **Choice:** the universe goes from 9 symbols to 12: JPM (finance), LLY (health) and WMT
  (consumer staples) are added to the 6 ETFs and the 3 tech stocks.
- **Why:**
  - **A book beyond tech.** 6 of the 9 symbols were tech or held much of it (QQQ, XLK,
    AAPL, MSFT, NVDA, and SPY in part): their forecasts moved together, and so did Kelly's
    positions.
  - **News to evaluate (step 13).** Alpaca's news tags no article with the sector ETFs and
    only 4 with QQQ over the backtest's 60 sessions; AAPL, MSFT and NVDA get about 4 a
    session. Over the same window JPM gets 4.2 a session, LLY 2.1, WMT 2.6, with an
    article in the 24 hours before 98%, 93% and 89% of the cycle times
    (`scripts/news_coverage.py`). The news ablation goes from 3 symbols to 6, in 4 sectors.
  - Not for an edge: the backtest found p_up has no direction in any sector (D-028);
    more sectors spread the book, they do not make the forecasts better.
- **Checked:** all three are tradable, shortable and easy to borrow on Alpaca. They
  usually report earnings from mid-January, so none is expected in the first weeks of trading
  (D-018 still has no earnings dates).
- **Costs:** Timestral forecasts 12 symbols a cycle instead of 9 (well within the
  20-minute limit, D-038); the frozen backtest results cover the 9 old symbols until the
  backtest is run again.
- **Alternatives:** GS (more news than JPM, less liquid); XOM or CVX for energy (about 80%
  of cycles with news; XLE covers the sector); AMZN (100% of cycles with news, but close
  to tech); TSLA (ranges too wide for the 5% max loss, D-025: most positions refused).

## D-064 — The signals reach the agent one named line per symbol, without last_close

- **Date:** 2026-12-15 · **Status:** Proposed
- **Choice:** the prompt gives each symbol's signals on one line, every value named
  (`- SPY: price 700.5250, median_price 702.6209, median_return 0.0030, p_up 0.5844,
  range_width 0.0394`), instead of the pandas table. `last_bar` and `last_close` leave the
  prompt and the system prompt; the journal and the calibration (D-051) still keep them.
- **Why:** in cycles 8, 9, 12 and 13 of production, Kelly's theses cite `last_close` as
  "the live price" (SPY in cycle 13: "live price 702.1100", the last close; the live price
  was 700.5250). In cycle 12 it read three symbols one column off: `last_close` as
  `median_price` and `median_price` as the live price. The table's first column is a
  timestamp with a space in it and its index name sits on a line of its own, so the
  columns are easy to lose. `p_up` was read right every time, so no direction broke the
  band (D-023), but some targets (MSFT, LLY, cycle 12) are last closes and one keep (XLF
  short, cycle 9) cites a median below a price it was in fact above. The rationale check
  (D-052) cannot see it: the wrong numbers are in the prompt, under another name.
- **Revises D-054's alternative:** D-054 kept `last_close` because it explains the live
  price's distance from the bars. That use did not show in the journal; being mistaken
  for the live price did. Every signal is measured from `price`, so the agent needs no
  other price.
- **Costs:** cycles before this change keep the old table in their journaled prompt.
  The agent no longer sees how old the last bar is (about 20 minutes in a normal cycle).
- **Alternatives:** keep the table with `last_close` renamed (two prices that look alike
  remain); JSON per symbol (as clear, more tokens).
