"""NOAA CPC daily degree days -> bronze.noaa_degree_days_raw (one row per file line, verbatim).

For each year downloads five files and saves them untouched under data/noaa/<year>/
(upload these to the shared Drive folder):
    StatesCONUS.Heating.txt, StatesCONUS.Cooling.txt   population-weighted, by state
    Population.Heating.txt,  Population.Cooling.txt    population-weighted, US (CONUS) row
    UtilityGas.Heating.txt                             gas-weighted heating, US (CONUS) row
Every line of every file is stored as published. Parsing, unpivoting and scoping to
US/PA/TX/NY/CA happen in silver (silver/jobs/noaa_clean.py).

Usage:
    make run JOB=bronze/jobs/noaa_ingest.py                  # 2010 .. current year, load
    uv run python bronze/jobs/noaa_ingest.py --dry-run       # download + count, no database
    uv run python bronze/jobs/noaa_ingest.py --start 2020 --end 2021

Critical (job stops, nothing from that file is loaded):
    - download fails (HTTP error / timeout)
    - the file is empty or is not UTF-8 text
Re-runs: a file whose latest loaded version has the same sha256 is skipped (no duplicates);
an updated file is loaded again as a new version, nothing is deleted.
After loading, the bronze quality checks in quality/noaa_checks.py run and log their counts.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import logging
import os
import sys
from datetime import date
from pathlib import Path

import requests

BASE_URL = "https://ftp.cpc.ncep.noaa.gov/htdocs/degree_days/weighted/daily_data"
# (file name stem, product) pairs downloaded for every year. Gas weighting exists for heating only.
FILES = (
    ("StatesCONUS", "Heating"),
    ("StatesCONUS", "Cooling"),
    ("Population", "Heating"),
    ("Population", "Cooling"),
    ("UtilityGas", "Heating"),
)
FIRST_YEAR = 2010
REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data" / "noaa"
TABLE = "bronze.noaa_degree_days_raw"
COLUMNS = ("source_url", "source_file", "file_sha256", "line_no", "raw_line")

log = logging.getLogger("noaa_ingest")


class CriticalError(Exception):
    """A problem that must stop the job."""


def split_lines(content: bytes) -> list[str]:
    """Split a file into its lines exactly as published (only the newline is removed)."""
    if not content.strip():
        raise CriticalError("file is empty")
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CriticalError(f"file is not UTF-8 text: {exc}") from exc
    lines = text.split("\n")
    if lines[-1] == "":  # file ends with a newline: no extra empty line
        lines.pop()
    return lines


def to_records(url: str, source_file: str, sha: str, lines: list[str]) -> list[tuple]:
    return [(url, source_file, sha, i, line) for i, line in enumerate(lines, start=1)]


def download(year: int, stem: str, product: str) -> tuple[str, str, bytes]:
    file_name = f"{stem}.{product}.txt"
    url = f"{BASE_URL}/{year}/{file_name}"
    try:
        resp = requests.get(url, timeout=60)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise CriticalError(f"download failed for {url}: {exc}") from exc
    out = DATA_DIR / str(year) / file_name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(resp.content)
    return url, f"{year}/{file_name}", resp.content


def latest_sha(conn, source_file: str) -> str | None:
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT file_sha256 FROM {TABLE} WHERE source_file = %s "
            "ORDER BY loaded_at DESC LIMIT 1",
            (source_file,),
        )
        row = cur.fetchone()
        return row[0] if row else None


def load(conn, records: list[tuple]) -> None:
    with conn.cursor() as cur:
        with cur.copy(f"COPY {TABLE} ({', '.join(COLUMNS)}) FROM STDIN") as copy:
            for rec in records:
                copy.write_row(rec)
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
    """Import quality/noaa_checks.py (the repo is not a package)."""
    spec = importlib.util.spec_from_file_location(
        "noaa_checks", REPO_ROOT / "quality" / "noaa_checks.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--start", type=int, default=FIRST_YEAR)
    parser.add_argument("--end", type=int, default=date.today().year)
    parser.add_argument("--dry-run", action="store_true", help="download + count, no database")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    conn = None if args.dry_run else connect()
    total = files_loaded = files_skipped = 0
    try:
        for year in range(args.start, args.end + 1):
            for stem, product in FILES:
                url, source_file, content = download(year, stem, product)
                sha = hashlib.sha256(content).hexdigest()
                try:
                    lines = split_lines(content)
                except CriticalError as exc:
                    raise CriticalError(f"{source_file}: {exc}") from exc
                if conn is not None and latest_sha(conn, source_file) == sha:
                    log.info("skip %s (same version already loaded)", source_file)
                    files_skipped += 1
                    continue
                if conn is not None:
                    load(conn, to_records(url, source_file, sha, lines))
                total += len(lines)
                files_loaded += 1
                log.info("%s: %d lines", source_file, len(lines))
    except CriticalError as exc:
        log.error("CRITICAL %s -- job stopped", exc)
        if conn is not None:
            conn.close()
        return 1

    verb = "parsed (dry run)" if args.dry_run else "loaded"
    log.info(
        "done: %d lines from %d files %s, %d files skipped",
        total,
        files_loaded,
        verb,
        files_skipped,
    )
    if conn is None:
        return 0
    try:
        return load_checks().run_checks(conn, include_silver=False)
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
