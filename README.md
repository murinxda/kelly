# Kelly

[![CI](https://github.com/murinxda/kelly/actions/workflows/ci.yml/badge.svg)](https://github.com/murinxda/kelly/actions/workflows/ci.yml)

Kelly is an autonomous trading agent. It runs a small long/short book of US ETFs and
large caps on an [Alpaca](https://alpaca.markets) paper account, three times per trading
day, with no one in the loop. [Timestral](https://mistral.ai/news/timestral/), Mistral's
time-series foundation model, forecasts the prices; Mistral Large 4 decides the positions;
plain code enforces the risk limits and places the orders.

**Live dashboard (read-only): <https://agentkelly.vercel.app>**: the book, every cycle
with what Kelly saw, decided and sent, and whether its decisions are sound.

![The dashboard's overview: Kelly's return against SPY, and its exposure within the limits](docs/images/overview.png)

## How it works

At 10:20, 12:20 and 15:20 New York time, the worker runs a **cycle**:

```mermaid
flowchart LR
    A[Market data<br/>Alpaca, FRED] --> B[Forecast<br/>Timestral-209M]
    B --> C[Decide<br/>Mistral Large 4]
    C -- targets --> D[Check<br/>risk engine, plain code]
    D -- verdict, up to 2 revisions --> C
    D --> E[Trade<br/>Alpaca orders + trailing stops]
    E --> F[(Journal<br/>Postgres)]
    F --> G[API → dashboard]
```

1. **Forecast:** Timestral forecasts the next 7 session hours of each of the 12 symbols
   as quantiles, with macro and calendar covariates. Code turns them into signals: median
   price, probability of a rise (p_up), width of the range.
2. **Decide:** Mistral Large 4 reads the signals, the positions and its earlier theses,
   calls tools when it needs more (a symbol's full forecast, its recent decisions), and
   proposes a target per symbol with a thesis, a horizon and the price that would prove
   it wrong.
3. **Check:** a risk engine in plain code caps sizes and exposure (15% per symbol, 100%
   gross, ±50% net), refuses positions on a near coin flip, and sets each stop beyond the
   forecast's noise and within a 5% loss. The LLM sees the verdict and may revise twice.
4. **Trade:** the approved targets become orders, capped by the live quote. A trailing
   stop at the broker protects each position between cycles.
5. **Journal:** everything is kept: inputs, forecasts, the full LLM conversation,
   decisions, verdicts, orders and fills. Any decision can be audited.

![A cycle on the dashboard: Kelly shorts XLF, its stop at the forecast's 90% quantile](docs/images/cycle.png)

**Design principles.** The LLM proposes, code decides: no limit lives only in a prompt. A
fixed pipeline with one decision step, not a free-roaming agent. Errors fail the cycle
loudly; the next one starts afresh from the broker's positions. The reasons behind each
choice are in [`docs/decisions.md`](docs/decisions.md) (`D-0xx` throughout the code).

## Results

Each part of the decision is measured against a baseline, and the result decides how Kelly
uses it ([full report](docs/evaluation.md)):

- **Timestral's ranges are calibrated**: 82% of outcomes inside the 80% range over 1,557
  replayed forecasts, and a lower CRPS than an empirical baseline. Stops and sizing are
  built on them.
- **Its direction is not an edge**: the median ties a random walk and p_up has an AUC of
  0.49. The p_up threshold is kept as a turnover filter, and said to be one.
- **The LLM does not make numbers up**: every number cited in its rationales is found in
  what it was given (328 of 328 so far).
- **Ideas are tested before they ship**: news scored by Mistral Small 4 and earnings dates
  were each run against a placebo, under a rule written before the run. Neither passed,
  so neither is used ([experiments](docs/experiments.md)).

## Quickstart

Prerequisites: [uv](https://docs.astral.sh/uv/) (it installs Python 3.12), Node.js 22, an
[Alpaca](https://app.alpaca.markets) paper account (the free data plan is enough) and a
[Mistral](https://console.mistral.ai/api-keys) API key with access to Mistral Large 4.
Timestral's weights download without a key (about 840 MB, 1.5 GB of RAM to run).

```bash
cd backend
uv sync
cp .env.example .env                       # then fill in the Alpaca and Mistral keys
uv run python -m kelly.worker --once --dry-run   # one full cycle now, no orders sent
uv run python -m kelly.worker              # run on schedule; add --dry-run to send no orders
```

The journal is a local SQLite file unless `DATABASE_URL` says otherwise. To see it in the
dashboard, start the API, then the frontend in another terminal:

```bash
(cd backend && uv run uvicorn kelly.api.app:app --reload)   # http://localhost:8000/health
(cd frontend && npm install && npm run dev)                  # http://localhost:3000
```

**Checks** (no key or network needed; CI runs them on every pull request):

```bash
(cd backend && uv run pytest && uv run ruff check . && uv run ruff format --check . && uv run mypy src tests scripts)
(cd frontend && npm run lint && npm test && npm run build)
```

Production (Docker Compose on a VM, Postgres, HTTPS, deploy on merge) is described in
[`docs/operations.md`](docs/operations.md).

## Repository layout

| Path | Content |
|---|---|
| `backend/src/kelly/` | The agent (Python, FastAPI): `data`, `forecast`, `agent`, `risk`, `execution`, `journal`, `cycle.py`, `worker.py` |
| `backend/src/kelly/api/` | The read-only API the dashboard calls |
| `backend/src/kelly/evaluation/` | Backtest, live calibration, rationale check, benchmark |
| `backend/src/kelly/experiments/` | News and earnings ablations, kept apart from the live code |
| `frontend/` | The dashboard (Next.js) |
| `docs/` | Evaluation report, experiments, operations, decisions, build plan |

## Documentation

- [`docs/evaluation.md`](docs/evaluation.md): how we know the decisions are sound, with results
- [`docs/experiments.md`](docs/experiments.md): news and earnings dates, tested and not kept
- [`docs/operations.md`](docs/operations.md): commands, Docker, production, deploys
- [`docs/decisions.md`](docs/decisions.md): every design decision and why (63 entries)
- [`docs/plan.md`](docs/plan.md): the build plan, step by step, as it was carried out
