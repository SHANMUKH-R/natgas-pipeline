"""bronze.stooq_file_raw -> silver.stooq_ng_futures_daily (front-month NG futures, daily).

Reads the newest loaded version of each Stooq file, parses its lines into typed rows (one per
trading day) and upserts them.

Usage:
    make run JOB=silver/jobs/stooq_clean.py
    uv run python silver/jobs/stooq_clean.py --schema scratch_rohan --bronze-schema scratch_rohan

Critical (job stops, silver is not changed):
    - bronze has no Stooq file
    - a line that does not have 5 fields, a date that is not YYYY-MM-DD, a price that is not a
      number, or a missing close
    - two lines with the same date (within or across files)
    - a zero or negative price, or a high below the low
After loading, the checks in quality/ng_futures_checks.py run and log their counts.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import logging
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TABLE = "stooq_ng_futures_daily"
COLUMNS = (
    "trade_date",
    "open_price",
    "high_price",
    "low_price",
    "close_price",
    "source_file",
    "bronze_sha256",
)
log = logging.getLogger("stooq_clean")


class CriticalError(Exception):
    """A problem that must stop the job before silver changes."""


def price(raw: str, field: str, where: str) -> float | None:
    raw = raw.strip()
    if raw == "":
        return None
    try:
        value = float(raw)
    except ValueError:
        raise CriticalError(f"{where}: {field} {raw!r} is not a number") from None
    if value <= 0:
        raise CriticalError(f"{where}: {field} {value} is not positive")
    return value


def parse_lines(lines: list[tuple[str, str, int, str]]) -> list[tuple]:
    """Lines (source_file, sha, line_no, text) -> silver rows; header lines are skipped."""
    rows, seen = [], {}
    for source_file, sha, line_no, text in lines:
        if line_no == 1:
            continue
        where = f"{source_file} line {line_no}"
        parts = text.split(",")
        if len(parts) != 5:
            raise CriticalError(f"{where}: expected 5 fields, got {len(parts)}: {text!r}")
        try:
            trade_date = dt.date.fromisoformat(parts[0].strip())
        except ValueError:
            raise CriticalError(f"{where}: date {parts[0]!r} is not YYYY-MM-DD") from None
        o, h, lo, c = (
            price(v, f, where)
            for v, f in zip(parts[1:], ("open", "high", "low", "close"), strict=True)
        )
        if c is None:
            raise CriticalError(f"{where}: no close")
        if h is not None and lo is not None and h < lo:
            raise CriticalError(f"{where}: high {h} below low {lo}")
        if trade_date in seen:
            raise CriticalError(f"{where}: {trade_date} already on {seen[trade_date]}")
        seen[trade_date] = where
        rows.append((trade_date, o, h, lo, c, source_file, sha))
    return rows


def latest_lines(conn, bronze_schema: str) -> list[tuple[str, str, int, str]]:
    """All lines of the newest loaded version of each file."""
    with conn.cursor() as cur:
        cur.execute(
            f"""
            WITH newest AS (
                SELECT DISTINCT ON (source_file) source_file, file_sha256
                FROM {bronze_schema}.stooq_file_raw
                ORDER BY source_file, loaded_at DESC
            )
            SELECT r.source_file, r.file_sha256, r.line_no, r.line_text
            FROM {bronze_schema}.stooq_file_raw AS r
            INNER JOIN newest AS n
                ON r.source_file = n.source_file AND r.file_sha256 = n.file_sha256
            ORDER BY r.source_file, r.line_no
            """
        )
        lines = cur.fetchall()
    if not lines:
        raise CriticalError(f"{bronze_schema}.stooq_file_raw has no file")
    return lines


def upsert(conn, rows: list[tuple], schema: str) -> None:
    ddl = (REPO_ROOT / "silver" / "tables" / f"{TABLE}.sql").read_text()
    cols = ", ".join(COLUMNS)
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in COLUMNS if c != "trade_date")
    with conn.cursor() as cur:
        if schema.startswith("scratch_"):
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
        cur.execute(ddl.replace("silver.", f"{schema}."))
        cur.execute(
            f"CREATE TEMP TABLE {TABLE}_stage (LIKE {schema}.{TABLE} INCLUDING DEFAULTS) "
            "ON COMMIT DROP"
        )
        with cur.copy(f"COPY {TABLE}_stage ({cols}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)
        cur.execute(
            f"INSERT INTO {schema}.{TABLE} ({cols}) SELECT {cols} FROM {TABLE}_stage "
            f"ON CONFLICT (trade_date) DO UPDATE SET {updates}, updated_at = NOW()"
        )
    conn.commit()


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
    spec = importlib.util.spec_from_file_location(
        "ng_futures_checks", REPO_ROOT / "quality" / "ng_futures_checks.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--schema", default="silver", help="target schema (scratch_<name> to test)")
    parser.add_argument(
        "--pm-schema", default="silver", help="where pm_market is (settlement check)"
    )
    parser.add_argument("--bronze-schema", default="bronze", help="where the raw file lines are")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.schema != "silver" and not args.schema.startswith("scratch_"):
        log.error("CRITICAL --schema must be silver or scratch_<name> -- job stopped")
        return 1
    with connect() as conn:
        try:
            rows = parse_lines(latest_lines(conn, args.bronze_schema))
        except CriticalError as exc:
            log.error("CRITICAL %s -- job stopped, %s unchanged", exc, args.schema)
            return 1
        upsert(conn, rows, args.schema)
        log.info("done: %s.%s=%d rows", args.schema, TABLE, len(rows))
        return load_checks().run_checks(
            conn, schema=args.schema, expected=len(rows), table=TABLE, pm_schema=args.pm_schema
        )


if __name__ == "__main__":
    sys.exit(main())
