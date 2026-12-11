# Operations

How to look inside Kelly, run it in Docker, deploy it and keep the dashboard in step with the
API. To run it on a laptop first, see the [Quickstart](../README.md#quickstart).

## The worker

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

## Commands

Optional, to check the set-up or look inside Kelly. Run them from `backend/` with
`uv run python -m <module>`:

| Module | What it does |
|---|---|
| `kelly.execution.broker` | Checks the Alpaca connection: prints the paper account and its open positions. |
| `kelly.forecast.pipeline` | Forecasts the whole universe with Timestral and prints the signals. |
| `kelly.agent.llm` | Asks Kelly for one decision (forecasts, account, Mistral Large 4) and prints the prompt, the targets and the risk engine's verdict on each submission. Sends no order. |
| `kelly.worker --once --dry-run` | Runs one full cycle now, journals it and stops, without sending orders. Outside market hours (9:30 to 16:00 New York) it decides but plans no order. **Without `--dry-run`, `--once` sends real orders on the paper account.** |
| `kelly.journal [cycle_id]` | Prints a cycle from the journal (inputs, prompt, submissions and verdicts, decisions, orders and fills); without an id, the last one. |

The evaluation scripts are listed in [evaluation.md](evaluation.md#run-it).

## Backend in Docker

Run the backend in Docker (the image does not hold the Timestral weights: the `kelly-hf`
volume keeps them after the first download, see [decisions](decisions.md), D-029):

```bash
cd backend
docker build -t kelly-backend .
docker run --rm -p 8000:8000 --env-file .env -v kelly-hf:/data/huggingface kelly-backend
```

The same image runs the modules above, for example
`docker run --rm --env-file .env -v kelly-hf:/data/huggingface kelly-backend python -m kelly.forecast.pipeline`.

## Backend in production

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

## Automatic deploys

This repository deploys on every merge to `main`: once CI passes, a GitHub Actions
workflow (`.github/workflows/deploy.yml`) runs `backend/deploy.sh` on the server over SSH.
The script builds the new image, waits for a running cycle to end, then restarts the
containers. D-043 explains it and lists the secrets it needs. Any other way to deploy
works as long as it does not restart the worker during a cycle.

## Dashboard

Any host for Next.js will do. The dashboard needs two environment variables, read on the
server only (no `NEXT_PUBLIC_` prefix): `KELLY_API_URL`, the API's address
(`https://` and `KELLY_API_HOST`), and `KELLY_API_TOKEN`, the same token as the backend's.
This one runs on Vercel, from the `frontend` folder, and deploys on every push to `main`
(D-049).

## API types

The API's types are generated from the backend's OpenAPI schema, so the pydantic models
stay the one definition. After changing a model the API returns, regenerate them (needs
`uv`, as for the backend); CI fails if the committed types are out of date:

```bash
cd frontend
npm run api-types   # writes src/lib/api-types.ts
```
