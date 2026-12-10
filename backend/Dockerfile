# Kelly backend image: the API, and the forecast and decision modules (D-029).
# Build from backend/:  docker build -t kelly-backend .

# --- Stage 1: install the locked dependencies into /app/.venv ---
FROM python:3.12-slim AS build

# uv, pinned to the version that wrote uv.lock.
COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /bin/uv

# git: Timestral is installed from its GitHub repository.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# Use the image's Python, copy files into the venv (no links to uv's cache),
# precompile to bytecode so the container starts faster.
ENV UV_PYTHON_DOWNLOADS=0 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1

WORKDIR /app

# Dependencies first, alone: this layer is rebuilt only when the lock file changes.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

# Then Kelly itself, installed as a package (not editable: no link back to the sources).
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# --- Stage 2: the runtime image, without uv or git ---
FROM python:3.12-slim

# A plain user: the app does not run as root.
RUN useradd --create-home kelly

COPY --from=build --chown=kelly:kelly /app/.venv /app/.venv

# Hugging Face cache (Timestral weights, about 840 MB): downloaded at the first forecast,
# kept across restarts by mounting a volume on /data/huggingface.
ENV PATH="/app/.venv/bin:$PATH" \
    HF_HOME=/data/huggingface
RUN mkdir -p /data/huggingface && chown kelly:kelly /data/huggingface

USER kelly
WORKDIR /app
EXPOSE 8000

# Secrets come from the environment (docker run --env-file .env), never from the image.
CMD ["uvicorn", "kelly.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
