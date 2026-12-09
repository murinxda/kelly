# Kelly

Kelly is an autonomous paper-trading agent. It trades a small long/short book on an
[Alpaca](https://alpaca.markets) paper account, deciding its positions with a Mistral LLM
helped by forecasts from [Timestral](https://mistral.ai/news/timestral/), Mistral's time-series
foundation model.

- [`PLAN.md`](PLAN.md): architecture and build steps.
- [`decisions.md`](decisions.md): why it is built this way.

## Repository layout

| Folder | Content |
|---|---|
| `backend/` | Python (FastAPI): the agent, its API |
| `frontend/` | Next.js: the read-only dashboard |

## Prerequisites

- [uv](https://docs.astral.sh/uv/) (installs Python 3.12 for you)
- Node.js 22 and npm

## Backend

```bash
cd backend
uv sync
cp .env.example .env   # then fill in your Alpaca paper and Mistral keys
uv run uvicorn kelly.main:app --reload   # http://localhost:8000/health
```

Check the Alpaca paper account connection (prints the account and open positions):

```bash
cd backend
uv run python -m kelly.broker
```

Forecast the whole universe with Timestral and print the signals (the first run downloads
the Timestral-209M weights, about 840 MB, to the Hugging Face cache; running the model needs
about 1.5 GB of RAM):

```bash
cd backend
uv run python -m kelly.pipeline
```

Ask Kelly for a decision: forecasts, the paper account and one call to Mistral Large 4
(needs `MISTRAL_API_KEY`). It prints the prompt, the target positions and the risk engine's
verdict on each submission; no order is sent:

```bash
cd backend
uv run python -m kelly.llm
```

Run Kelly on its own: the worker runs a cycle at 10:20, 12:20 and 15:20 New York time on
each trading day (forecast, decision, orders on the paper account, journal). It logs each
step, a summary of each cycle (decisions, approved sizes, notes, orders) and when the next
one is due. It runs until stopped (Ctrl-C). With `--dry-run` it does everything
but send orders:

```bash
cd backend
uv run python -m kelly.worker --dry-run
```

To test a change, run one cycle now and stop with `--once`. Outside market hours (9:30 to
16:00 New York) the cycle sees the market closed: it decides and journals, but plans no
order. Without `--dry-run`, `--once` sends real orders on the paper account:

```bash
cd backend
uv run python -m kelly.worker --once --dry-run
```

Read a cycle from the journal (inputs, prompt, each submission with the risk engine's
verdict, decisions with their thesis and notes, orders and fills); without an id, the last
cycle:

```bash
cd backend
uv run python -m kelly.journal [cycle_id]
```

Run the backend in Docker (the image does not hold the Timestral weights: the `kelly-hf`
volume keeps them after the first download, see `decisions.md`, D-029):

```bash
cd backend
docker build -t kelly-backend .
docker run --rm -p 8000:8000 --env-file .env -v kelly-hf:/data/huggingface kelly-backend
```

The same image runs the modules above, for example
`docker run --rm --env-file .env -v kelly-hf:/data/huggingface kelly-backend python -m kelly.pipeline`.

In production, Docker Compose runs the API and the worker from that image, restarted if
they stop. The journal is the managed Postgres at `DATABASE_URL` (there is no database
container, D-041), so `backend/.env` on the server must set it, with the production Alpaca
keys (D-030); Compose refuses to start without it. Every `docker compose` command reads it:

```bash
cd backend
docker compose up -d --build     # start, or update after a git pull
docker compose logs -f worker    # the cycles and their summaries
docker compose run --rm worker python -m kelly.worker --once --dry-run
docker compose run --rm worker python -m kelly.journal   # the last cycle
docker compose down
```

Checks:

```bash
cd backend
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy src tests
```

## Frontend

```bash
cd frontend
npm install
npm run dev   # http://localhost:3000
```

Checks:

```bash
cd frontend
npm run lint
npm run build
```
