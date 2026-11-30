"""Stooq NG.F front-month futures file(s) -> bronze.stooq_file_raw (one row per line).

Loads every CSV in data/stooq/ (date,open,high,low,close; how the file was obtained is
documented in bronze/tables/stooq_file_raw.sql) exactly as it is: one row per line, header
included. Typing and cleaning happen in silver (silver/jobs/stooq_clean.py).

Usage:
    make run JOB=bronze/jobs/stooq_ingest.py
    uv run python bronze/jobs/stooq_ingest.py --schema scratch_rohan   # test in a scratch schema

Critical (job stops, nothing is loaded):
    - data/stooq/ has no CSV file, or a file is empty
    - a file's first line is not the expected header (date,open,high,low,close)
Re-runs: a file whose sha256 is already loaded is skipped; a changed file is loaded as a new
version, nothing is deleted.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data" / "stooq"
DDL_FILE = REPO_ROOT / "bronze" / "tables" / "stooq_file_raw.sql"
HEADER = "date,open,high,low,close"
log = logging.getLogger("stooq_ingest")


class CriticalError(Exception):
    """A problem that must stop the job before anything is loaded."""


def read_file(path: Path) -> tuple[str, list[str]]:
    """(sha256 of the file, its lines without line breaks); stop on an empty file or bad header."""
    content = path.read_bytes()
    lines = content.decode("utf-8").splitlines()
    if not lines:
        raise CriticalError(f"{path.name} is empty")
    if lines[0].strip().lower() != HEADER:
        raise CriticalError(f"{path.name}: header is {lines[0]!r}, expected {HEADER!r}")
    return hashlib.sha256(content).hexdigest(), lines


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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--schema", default="bronze", help="target schema (scratch_<name> to test)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.schema != "bronze" and not args.schema.startswith("scratch_"):
        log.error("CRITICAL --schema must be bronze or scratch_<name> -- job stopped")
        return 1
    try:
        files = sorted(DATA_DIR.glob("*.csv"))
        if not files:
            raise CriticalError(f"no CSV file in {DATA_DIR}")
        parsed = {f.name: read_file(f) for f in files}
    except CriticalError as exc:
        log.error("CRITICAL %s -- job stopped, nothing loaded", exc)
        return 1
    table = f"{args.schema}.stooq_file_raw"
    with connect() as conn, conn.cursor() as cur:
        if args.schema.startswith("scratch_"):
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS {args.schema}")
        cur.execute(DDL_FILE.read_text().replace("bronze.", f"{args.schema}."))
        cur.execute(f"SELECT DISTINCT file_sha256 FROM {table}")
        known = {row[0] for row in cur.fetchall()}
        loaded = 0
        for name, (sha, lines) in parsed.items():
            if sha in known:
                log.info("%s: unchanged (already loaded), skipped", name)
                continue
            with cur.copy(
                f"COPY {table} (source_file, file_sha256, line_no, line_text) FROM STDIN"
            ) as copy:
                for i, line in enumerate(lines, start=1):
                    copy.write_row((name, sha, i, line))
            loaded += 1
            log.info("%s: loaded %d lines (header + %d rows)", name, len(lines), len(lines) - 1)
        conn.commit()
    log.info("done: %d of %d files loaded into %s", loaded, len(parsed), table)
    return 0


if __name__ == "__main__":
    sys.exit(main())
