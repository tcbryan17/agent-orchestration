"""Delete run history older than the retention period (run this on a schedule).

Connects with RETENTION_DATABASE_URL (the role that may DELETE), falling back to DATABASE_URL,
which fails on the real deployment because the app role cannot delete (ADR 0005).
"""

import argparse

from psycopg_pool import ConnectionPool

from agent_orchestration.config import settings
from agent_orchestration.retention import purge_older_than
from agent_orchestration.store import PostgresEventStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=settings.retention_days)
    parser.add_argument("--dry-run", action="store_true", help="list runs, delete nothing")
    args = parser.parse_args(argv)
    url = settings.retention_database_url or settings.database_url
    if url is None:
        print("RETENTION_DATABASE_URL (or DATABASE_URL) is not set")
        return 2
    with ConnectionPool(url.get_secret_value(), min_size=1, max_size=1) as pool:
        removed = purge_older_than(PostgresEventStore(pool), args.days, dry_run=args.dry_run)
    verb = "would delete" if args.dry_run else "deleted"
    print(f"{verb} {len(removed)} run(s) older than {args.days} days")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
