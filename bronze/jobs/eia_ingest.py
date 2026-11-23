"""EIA prices and gas storage (open data API v2) -> bronze.eia_series_raw.

Pulls three series from the U.S. Energy Information Administration API, page by page, and
stores each record as published: one row per record, one text column per field.
    RNGWHHD               Henry Hub natural gas spot price, daily      (natural-gas/pri/fut)
    RWTC                  Cushing, OK WTI crude oil spot price, daily  (petroleum/pri/spt)
    NW2_EPG0_SWO_R48_BCF  Lower 48 working gas in storage, weekly      (natural-gas/stor/wkly)
Each page is saved under data/eia/ (upload these to the shared Drive folder). Typing and
cleaning happen in silver (silver/jobs/eia_clean.py).

Needs a free API key (https://www.eia.gov/opendata/register.php) in .env as EIA_API_KEY. The
key is never written anywhere: stored URLs are built without it, and it is masked in saved
pages and in error messages.

Usage:
    make run JOB=bronze/jobs/eia_ingest.py                # fetch + load
    uv run python bronze/jobs/eia_ingest.py --dry-run     # fetch + count, no database

Critical (job stops, nothing is loaded):
    - EIA_API_KEY is not set
    - a request fails (HTTP error / timeout) or a page does not have response.data and
      response.total
    - records fetched for a series != the total the API reports for it, or the total is 0
    - a record has no series or period, belongs to another series, or two records share a
      series + period
    - a record has a field that bronze has no column for (EIA added a field: add the column
      first, otherwise the load would silently drop it)
Re-runs: a record whose latest loaded version has the same sha256 is skipped (no duplicates);
a record EIA revised is loaded again as a new version, nothing is deleted.
After loading, the bronze quality checks in quality/eia_checks.py run and log their counts.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import logging
import os
import re
import sys
from pathlib import Path

import requests

API_URL = "https://api.eia.gov/v2"
# series id -> (API route, frequency)
SERIES = {
    "RNGWHHD": ("natural-gas/pri/fut", "daily"),
    "RWTC": ("petroleum/pri/spt", "daily"),
    "NW2_EPG0_SWO_R48_BCF": ("natural-gas/stor/wkly", "weekly"),
}
PAGE_SIZE = 5000  # the API returns at most 5,000 records per request
REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data" / "eia"
DDL_FILE = REPO_ROOT / "bronze" / "tables" / "eia_series_raw.sql"
TABLE = "bronze.eia_series_raw"
LINEAGE_COLUMNS = ("route", "source_url", "record_sha256")
COLUMN_RE = re.compile(r"^\s+([a-z][a-z0-9_]*) TEXT,?$", re.MULTILINE)
MASK = "***"

log = logging.getLogger("eia_ingest")


class CriticalError(Exception):
    """A problem that must stop the job."""


def published_columns(ddl: str) -> list[str]:
    """The published-field columns of the bronze table, read from its definition file."""
    columns = [c for c in COLUMN_RE.findall(ddl) if c not in LINEAGE_COLUMNS]
    if not columns:
        raise CriticalError(f"no TEXT columns found in {DDL_FILE.name}")
    return columns


def column_name(field: str) -> str:
    """API field name -> bronze column name ('area-name' -> 'area_name')."""
    return field.replace("-", "_")


def record_sha(record: dict) -> str:
    """Hash of one record as published (key order does not matter)."""
    canonical = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def to_row(record: dict, route: str, url: str, columns: list[str]) -> tuple:
    """One bronze row: lineage + every published field as text (null or absent -> None)."""
    by_column = {column_name(field): value for field, value in record.items()}
    if len(by_column) != len(record):
        raise CriticalError(f"two fields of a record map to the same column: {sorted(record)}")
    unknown = sorted(set(by_column) - set(columns))
    if unknown:
        raise CriticalError(
            f"record {record.get('series')!r} {record.get('period')!r} has fields bronze has "
            f"no column for: {unknown}"
        )
    values = (None if by_column.get(c) is None else str(by_column[c]) for c in columns)
    return (route, url, record_sha(record), *values)


def check_records(series: str, records: list[dict], expected: int) -> None:
    """Fail loudly if the extract is not exactly what the API says it should be."""
    if expected == 0:
        raise CriticalError(f"{series}: the API reports 0 records (wrong route or series id?)")
    if len(records) != expected:
        raise CriticalError(f"{series}: fetched {len(records)} records, API total is {expected}")
    if any(not r.get("period") for r in records):
        raise CriticalError(f"{series}: a record has no period")
    other = sorted({str(r.get("series")) for r in records} - {series})
    if other:
        raise CriticalError(f"{series}: the extract contains other series: {other}")
    periods = [r["period"] for r in records]
    if len(set(periods)) != len(periods):
        raise CriticalError(
            f"{series}: {len(periods) - len(set(periods))} duplicate periods in the extract"
        )


def page_params(series: str, frequency: str, offset: int) -> dict:
    return {
        "frequency": frequency,
        "data[0]": "value",
        "facets[series][]": series,
        "sort[0][column]": "period",
        "sort[0][direction]": "asc",
        "offset": offset,
        "length": PAGE_SIZE,
    }


def public_url(route: str, params: dict) -> str:
    """The request URL as stored in bronze: everything except the API key."""
    return requests.Request("GET", f"{API_URL}/{route}/data/", params=params).prepare().url


def get_page(session: requests.Session, key: str, route: str, params: dict):
    """One page: (url without the key, body with the key masked, records, API total)."""
    url = public_url(route, params)
    try:
        resp = session.get(
            f"{API_URL}/{route}/data/", params={**params, "api_key": key}, timeout=60
        )
        resp.raise_for_status()
        body = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise CriticalError(f"request failed for {url}: {str(exc).replace(key, MASK)}") from None
    response = body.get("response") if isinstance(body, dict) else None
    data = response.get("data") if isinstance(response, dict) else None
    if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
        raise CriticalError(f"response.data is not a list of records: {url}")
    try:
        total = int(response["total"])
    except (KeyError, TypeError, ValueError):
        raise CriticalError(f"response.total is missing or not a number: {url}") from None
    return url, resp.content.replace(key.encode(), MASK.encode()), data, total


def fetch_series(
    session: requests.Session, key: str, series: str, save_dir: Path | None
) -> tuple[list[tuple[str, dict]], int]:
    """Every record of one series as (page url, record), oldest first, plus the API total."""
    route, frequency = SERIES[series]
    out: list[tuple[str, dict]] = []
    offset, total = 0, 0
    while True:
        url, content, page, total = get_page(
            session, key, route, page_params(series, frequency, offset)
        )
        if save_dir is not None and page:
            save_dir.mkdir(parents=True, exist_ok=True)
            (save_dir / f"{series}_offset_{offset:06d}.json").write_bytes(content)
        out.extend((url, record) for record in page)
        log.info("%s offset=%d: %d records (API total %d)", series, offset, len(page), total)
        if len(page) < PAGE_SIZE:
            return out, total
        offset += PAGE_SIZE


def latest_shas(conn) -> dict[tuple[str, str], str]:
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT DISTINCT ON (series, period) series, period, record_sha256 FROM {TABLE} "
            "ORDER BY series, period, loaded_at DESC"
        )
        return {(series, period): sha for series, period, sha in cur.fetchall()}


def ensure_table(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(DDL_FILE.read_text())
    conn.commit()


def load(conn, rows: list[tuple], columns: list[str]) -> None:
    cols = ", ".join((*LINEAGE_COLUMNS, *columns))
    with conn.cursor() as cur:
        with cur.copy(f"COPY {TABLE} ({cols}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)
    conn.commit()


def api_key() -> str:
    from dotenv import load_dotenv

    load_dotenv(REPO_ROOT / ".env")
    key = (os.environ.get("EIA_API_KEY") or "").strip()
    if not key:
        raise CriticalError("EIA_API_KEY is not set (see .env.example)")
    return key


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
    """Import quality/eia_checks.py (the repo is not a package)."""
    spec = importlib.util.spec_from_file_location(
        "eia_checks", REPO_ROOT / "quality" / "eia_checks.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="fetch + count, no database")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    conn = None
    try:
        columns = published_columns(DDL_FILE.read_text())
        key = api_key()
        session = requests.Session()
        rows: dict[tuple[str, str], tuple] = {}
        for series, (route, _) in SERIES.items():
            fetched, total = fetch_series(session, key, series, DATA_DIR)
            check_records(series, [record for _, record in fetched], total)
            for url, record in fetched:
                rows[(series, record["period"])] = to_row(record, route, url, columns)
            log.info("%s: fetched %d records, API total %d", series, len(fetched), total)

        if args.dry_run:
            log.info("done: %d records parsed (dry run), nothing loaded", len(rows))
            return 0

        conn = connect()
        ensure_table(conn)
        known = latest_shas(conn)
        new_rows = [row for rec_key, row in rows.items() if known.get(rec_key) != row[2]]
        if new_rows:
            load(conn, new_rows, columns)
        log.info(
            "done: %d records loaded, %d skipped (same version already loaded)",
            len(new_rows),
            len(rows) - len(new_rows),
        )
        return load_checks().run_checks(conn, include_silver=False)
    except CriticalError as exc:
        log.error("CRITICAL %s -- job stopped", exc)
        return 1
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    sys.exit(main())
