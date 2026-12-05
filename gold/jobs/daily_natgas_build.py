"""EIA spot prices + NOAA US degree days -> gold.daily_natgas (the day-by-day serving table).

The transform is SQL: gold/jobs/daily_natgas_build.sql, one INSERT ... SELECT with a row for
every calendar day. This file applies the table definition, runs the SQL and the quality checks
in one transaction, and commits only if every critical check passes.

Usage:
    make run JOB=gold/jobs/daily_natgas_build.py

Run order: the bronze and silver jobs for EIA and NOAA, then this job. Run
gold/jobs/weekly_natgas_build.py first when both are rebuilt, so the check that compares the two
tables sees the same load.

Critical (job stops, gold is left as it was):
    - a source table is missing or empty
    - a critical check in quality/daily_natgas_checks.py fails (a missing or repeated day, or a
      value that differs from the Python recomputation)
Recoverable (logged, rows still written):
    - weekdays without a Henry Hub price, a weekly high or low that differs from
      gold.weekly_natgas, price and weather ending on different days
"""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TABLE = "gold.daily_natgas"
DDL_FILE = REPO_ROOT / "gold" / "tables" / "daily_natgas.sql"
BUILD_SQL_FILE = REPO_ROOT / "gold" / "jobs" / "daily_natgas_build.sql"
SOURCES = ("silver.eia_spot_price_daily", "silver.noaa_degree_days_daily")

log = logging.getLogger("daily_natgas_build")


def empty_sources(conn) -> list[str]:
    """Source tables that do not exist or have no rows."""
    empty = []
    with conn.cursor() as cur:
        for table in SOURCES:
            cur.execute("SELECT to_regclass(%s)", (table,))
            if cur.fetchone()[0] is None:
                empty.append(table)
                continue
            cur.execute(f"SELECT EXISTS (SELECT 1 FROM {table})")
            if not cur.fetchone()[0]:
                empty.append(table)
    return empty


def build(conn) -> int:
    """Create the table if needed and upsert every day. Does not commit."""
    with conn.cursor() as cur:
        cur.execute("CREATE SCHEMA IF NOT EXISTS gold")
        cur.execute(DDL_FILE.read_text())
        cur.execute(BUILD_SQL_FILE.read_text())
        return cur.rowcount


def connect():
    import psycopg
    from dotenv import load_dotenv

    load_dotenv(REPO_ROOT / ".env")
    return psycopg.connect(
        host=os.environ["PGHOST"],
        port=os.environ.get("PGPORT", "5432"),
        dbname=os.environ.get("PGDATABASE", "postgres"),
        user=os.environ["PGUSER"],
        password=os.environ["PGPASSWORD"],
        sslmode=os.environ.get("PGSSLMODE", "require"),
    )


def load_checks():
    """Import quality/daily_natgas_checks.py (the repo is not a package)."""
    spec = importlib.util.spec_from_file_location(
        "daily_natgas_checks", REPO_ROOT / "quality" / "daily_natgas_checks.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    conn = connect()
    try:
        missing = empty_sources(conn)
        if missing:
            log.error("CRITICAL missing or empty: %s -- run their jobs first", ", ".join(missing))
            return 1
        rows = build(conn)
        log.info("built: %d days upserted into %s (not committed yet)", rows, TABLE)
        if load_checks().run_checks(conn):
            conn.rollback()
            log.error("CRITICAL a check failed -- rolled back, %s is as it was", TABLE)
            return 1
        conn.commit()
        log.info("done: %d days committed", rows)
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
