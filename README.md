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

Deploying to a VM (D-042): Ubuntu 24.04 LTS, **4 GB of RAM** (a cycle peaks at 2.0 GB),
IPv4 (GitHub and some APIs are IPv4 only), SSH by key. Once, on the VM:

1. Install Docker from [Docker's apt repository](https://docs.docker.com/engine/install/ubuntu/),
   add the user to the `docker` group, and add 2 GB of swap (headroom for the image build).
2. Secure it: `sudo apt-get full-upgrade` then reboot if asked, `unattended-upgrades` for
   daily security updates, `PermitRootLogin no`, and `ufw` denying all incoming traffic but
   SSH. In the provider's firewall (Lightsail: Networking), open only ports 22 and 443.
   **Docker bypasses `ufw` for published ports**, so the provider's firewall is the one
   that counts. The API's port 8000 is not published: only Caddy reaches it (D-049).
3. Clone with a read-only deploy key: `ssh-keygen -t ed25519 -f ~/.ssh/kelly_deploy`, add
   the public key in GitHub (Settings, Deploy keys, write access unticked), point
   `github.com` to that key in `~/.ssh/config`, then `git clone git@github.com:murinxda/kelly.git`.
4. `cd kelly/backend && cp .env.example .env && chmod 600 .env`, then fill in the
   **production** Alpaca keys, the Mistral key and the Neon URL with `postgresql+psycopg://`
   in place of `postgresql://`. For the dashboard (D-049): `KELLY_API_TOKEN`, a long random
   string (`openssl rand -hex 32`), and `KELLY_API_HOST`, the API's public name (without a
   domain, the VM's IP with dashes and `.sslip.io`). Caddy gets its HTTPS certificate on
   the first start; `curl https://$KELLY_API_HOST/health` answers `{"status":"ok"}`.
5. Check before trading: `docker compose run --rm worker python -m kelly.broker` must show
   the production account; one `--once --dry-run` cycle creates the tables in Neon and
   downloads the weights; `python -m kelly.journal` reads it back. Then `docker compose up -d`.

Updates are automatic (D-043): when CI passes on `main`, the Deploy workflow runs
`backend/deploy.sh` on the VM over SSH. The script moves to the commit whose CI passed (never
an unchecked later one, never back), builds the image while the old containers run, waits
for a running cycle to end (30 minutes at most), then restarts them. By hand, on the VM:
`~/kelly/backend/deploy.sh [sha]` (without a sha, the latest `main`). To set it up once:

1. Make a key for GitHub on your machine, `ssh-keygen -t ed25519 -N "" -f kelly-actions`,
   and allow it on the VM to run the script only: append to `~/.ssh/authorized_keys`
   `command="/home/ubuntu/kelly/backend/deploy.sh",restrict ` followed by `kelly-actions.pub`.
2. Add three repository secrets (Settings, Secrets and variables, Actions): `VM_SSH_KEY`
   (the private key), `VM_HOST` (the VM's IP) and `VM_KNOWN_HOSTS` (the VM's line from
   your `~/.ssh/known_hosts`, so the runner never trusts an unknown server). Then delete
   the private key from your machine.
3. SSH must stay open to GitHub's runners, whose addresses change: do not restrict port 22
   to your own IP in the provider's firewall.

Checks:

```bash
cd backend
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy src tests
```

## Evaluation

Are Kelly's decisions sound? Four scripts, run by hand from `backend/`; the dashboard's
Evaluation page (`/evaluation` in the API) shows the same numbers.

The **backtest** replays Timestral at the cycle hours of the last 30 sessions and scores
it against naive baselines (D-028). It takes about 7 minutes of Timestral, too long for
the API, so it is frozen: `--json` writes its results to
`backend/src/kelly/backtest_results.json`, which goes into the image and is served by
`/evaluation`. To refresh it (before a demo, say): run it locally, commit the file, merge.

```bash
cd backend
uv run python -m kelly.backtest --json
```

The other three read the journal at `DATABASE_URL`, so they are computed on each call by
the API too: the live forecasts against the closes that followed (D-051), the numbers
Kelly cites looked up in what it saw (D-052), and Kelly's return against SPY held at its
own net exposure (D-053).

```bash
cd backend
uv run python -m kelly.calibration
uv run python -m kelly.rationale_check
uv run python -m kelly.benchmark
```

On the production journal, run them on the server, e.g.
`docker compose run --rm worker python -m kelly.calibration`.

## Frontend

```bash
cd frontend
npm install
npm run dev   # http://localhost:3000
npm test      # Node's own test runner, no browser
```

The dashboard reads Kelly's API on the server, never from the browser. `KELLY_API_URL` sets
where it is (default `http://localhost:8000`: run the backend's `uvicorn` alongside). Pages
are cached and refreshed every minute; without an API they show it as unavailable.

Deploying on Vercel (D-049), once the API answers over HTTPS on the VM (see the backend's
deployment above):

1. In Vercel, add a project from this GitHub repository, with **Root Directory**
   `frontend` (the framework, Next.js, is detected).
2. Set two environment variables, for Production: `KELLY_API_URL`, the API's address
   (`https://` and `KELLY_API_HOST`), and `KELLY_API_TOKEN`, the same token as in the VM's
   `backend/.env`. Neither has the `NEXT_PUBLIC_` prefix: they stay on Vercel's server.
3. Deploy. Every push to `main` deploys again. The server functions run in Frankfurt
   (`frontend/vercel.json`), next to the VM.

The API's types are generated from the backend's OpenAPI schema, so the pydantic models
stay the one definition. After changing a model the API returns, regenerate them (needs
`uv`, as for the backend); CI fails if the committed types are out of date:

```bash
cd frontend
npm run api-types   # writes src/lib/api-types.ts
```

Checks:

```bash
cd frontend
npm run lint
npm run build
```
