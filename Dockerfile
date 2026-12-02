# Container image for the API. It follows the pattern of the sibling project multimodal-doc-rag
# (multi-stage, pinned base, non-root user, health check). Not built or deployed yet: hosting is
# still a Proposed decision (docs/decisions/0006-public-demo-hosting.md).
#
# Docker concepts used here, for the owner:
#  * An IMAGE is a frozen filesystem + start command. A CONTAINER is a running copy of it.
#  * A MULTI-STAGE build uses several `FROM` blocks. Early stages ("builder") may contain
#    caches and build tools; the final stage copies only the finished result, so the shipped
#    image is smaller and has less in it to attack.
#  * Each instruction (FROM, RUN, COPY) makes a cached LAYER. Put things that change rarely
#    (dependencies) before things that change often (our code), so rebuilds are fast.
#  * `.dockerignore` lists files that are never sent to the build (secrets, local data).
#
# Build:  docker build -t agent-orchestration:test .
# Run:    docker run --rm -p 8000:8000 -e ANTHROPIC_API_KEY=... -e SEC_USER_AGENT=... \
#           agent-orchestration:test
# Config comes from environment variables at run time. No env file is baked into the image.

# ---- Stage 1: builder -------------------------------------------------------------------
# Pinned to an exact patch tag so builds are repeatable; upgrade deliberately.
FROM python:3.12.16-slim-bookworm AS builder

# Copy the uv binary from its official image (pinned; matches the build backend in pyproject).
COPY --from=ghcr.io/astral-sh/uv:0.12.5 /uv /usr/local/bin/uv

# UV_COMPILE_BYTECODE: precompile .pyc for faster start. UV_LINK_MODE=copy: real copies
# (hardlinks across layers don't work). UV_PYTHON_DOWNLOADS=never: use this image's Python.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# Layer 1: third-party dependencies only. Reused until pyproject.toml or uv.lock changes.
# --locked fails if the lock is stale; --no-dev skips pytest/ruff/mypy.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-editable

# Layer 2: our package. README.md is needed because pyproject.toml names it as the readme.
COPY README.md ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# ---- Stage 2: runtime -------------------------------------------------------------------
FROM python:3.12.16-slim-bookworm AS runtime

# A dedicated unprivileged user. If the app were ever compromised, the attacker is not root
# inside the container. Fixed numeric UID so hosts can enforce "runAsNonRoot".
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

# Only the finished virtualenv comes across: no uv, no build caches, no source tree.
COPY --from=builder --chown=app:app /app/.venv /app/.venv

# The prompts and the preset demo tasks are data files the package reads at run time. The
# package is installed into the virtualenv, so it cannot find them by walking up from its own
# file the way it does in a source checkout; the two ENV lines below tell it where they are.
COPY --chown=app:app prompts /app/prompts
COPY --chown=app:app demo_tasks.toml /app/demo_tasks.toml

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8000 \
    PROMPTS_DIR=/app/prompts \
    DEMO_TASKS_PATH=/app/demo_tasks.toml \
    EDGAR_CACHE_DIR=/tmp/edgar-cache

WORKDIR /app
USER app

# Documentation only (it does not publish the port); `docker run -p` or the host does.
EXPOSE 8000

# Docker runs this inside the container every 30s; three failures mark it "unhealthy".
# Python's stdlib is used so the image needs no curl. Reads $PORT like the server does.
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import os,sys,urllib.request as u; sys.exit(0 if u.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8000')+'/health', timeout=2).status == 200 else 1)"]

# `sh -c` so $PORT is expanded; `exec` replaces the shell with uvicorn so it receives stop
# signals (SIGTERM) directly and shuts down cleanly. 0.0.0.0 = listen on all interfaces INSIDE
# the container (required for a published port to reach it). One worker, on purpose: the
# live-stream broker, rate limits and spend cap are in process memory (ADR 0005).
CMD ["sh", "-c", "exec uvicorn agent_orchestration.api:app --host 0.0.0.0 --port ${PORT:-8000}"]
