# Dependencies are locked; keep the build tool out of the runtime image.
FROM ghcr.io/astral-sh/uv:0.12.5 AS uv
FROM python:3.12-slim AS dependencies
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

FROM python:3.12-slim
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app/src \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    EDGAR_CACHE_DIR=/tmp/edgar-cache
WORKDIR /app
COPY --from=dependencies /app/.venv /app/.venv
COPY src/ ./src/
COPY prompts/ ./prompts/
COPY migrations/ ./migrations/
COPY scripts/purge_runs.py ./scripts/purge_runs.py
COPY demo_tasks.toml ./demo_tasks.toml
RUN chmod -R a+rX src prompts migrations scripts demo_tasks.toml
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "agent_orchestration.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-proxy-headers"]
