"""A tiny migration runner: applies migrations/NNNN_*.sql in order, once each (ADR 0005).

Same pattern as the sibling `multimodal-doc-rag` project. Each file runs in its own
transaction together with its bookkeeping row (Postgres DDL is transactional), and an
advisory lock makes two runners take turns instead of racing.
"""

from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql

from agent_orchestration.config import settings

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "migrations"
# Arbitrary constant naming our advisory lock. Postgres advisory locks are app-defined mutexes.
LOCK_ID = 7_265_002


def migrate(conn: psycopg.Connection[Any], directory: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply pending migrations; return the versions applied this run (empty if none)."""
    applied_now: list[str] = []
    conn.execute("SELECT pg_advisory_lock(%s)", (LOCK_ID,))
    conn.commit()
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
        conn.commit()
        for path in sorted(directory.glob("[0-9][0-9][0-9][0-9]_*.sql")):
            version = path.stem
            if version in done:
                continue
            with conn.transaction():
                conn.execute(sql.SQL(path.read_text()))
                conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))
            applied_now.append(version)
    finally:
        conn.rollback()  # clear any aborted transaction so the unlock can run
        conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_ID,))
        conn.commit()
    return applied_now


if __name__ == "__main__":
    if settings.database_url is None:
        raise SystemExit("DATABASE_URL is not set")
    with psycopg.connect(settings.database_url.get_secret_value()) as connection:
        applied = migrate(connection)
    print(f"applied: {', '.join(applied) if applied else 'nothing (up to date)'}")
