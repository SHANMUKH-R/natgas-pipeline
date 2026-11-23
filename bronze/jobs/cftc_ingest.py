"""CFTC Commitments of Traders (disaggregated, futures only) -> bronze.cftc_cot_raw.

Pulls every weekly report for NYMEX natural gas (contract code 023651) and NYMEX WTI crude
(067651) from CFTC's public Socrata API, page by page, and stores each record as published:
one row per record, one text column per field. Each page is saved untouched under data/cftc/
(upload these to the shared Drive folder). Typing and cleaning happen in silver
(silver/jobs/cftc_clean.py).

Usage:
    make run JOB=bronze/jobs/cftc_ingest.py                # fetch + load
    uv run python bronze/jobs/cftc_ingest.py --dry-run     # fetch + count, no database

Critical (job stops, nothing is loaded):
    - a request fails (HTTP error / timeout) or a page is not a JSON list of records
    - records fetched != the count the API reports for the same filter
    - two records share an id, or a record has no id
    - a record has a field that bronze has no column for (CFTC added a field: add the column
      first, otherwise the load would silently drop it)
Re-runs: a record whose latest loaded version has the same sha256 is skipped (no duplicates);
a record CFTC revised is loaded again as a new version, nothing is deleted.
After loading, the bronze quality checks in quality/cftc_checks.py run and log their counts.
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

DATASET_ID = "72hh-3qpy"  # Disaggregated - Futures Only
BASE_URL = f"https://publicreporting.cftc.gov/resource/{DATASET_ID}.json"
CONTRACT_CODES = ("023651", "067651")  # NYMEX natural gas, NYMEX WTI crude
WHERE = "cftc_contract_market_code in ({})".format(", ".join(f"'{c}'" for c in CONTRACT_CODES))
PAGE_SIZE = 1000
REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data" / "cftc"
DDL_FILE = REPO_ROOT / "bronze" / "tables" / "cftc_cot_raw.sql"
TABLE = "bronze.cftc_cot_raw"
LINEAGE_COLUMNS = ("source_url", "record_sha256")
COLUMN_RE = re.compile(r"^\s+([a-z][a-z0-9_]*) TEXT,?$", re.MULTILINE)

log = logging.getLogger("cftc_ingest")


class CriticalError(Exception):
    """A problem that must stop the job."""


def published_columns(ddl: str) -> list[str]:
    """The published-field columns of the bronze table, read from its definition file."""
    columns = [c for c in COLUMN_RE.findall(ddl) if c not in LINEAGE_COLUMNS]
    if not columns:
        raise CriticalError(f"no TEXT columns found in {DDL_FILE.name}")
    return columns


def record_sha(record: dict) -> str:
    """Hash of one record as published (key order does not matter)."""
    canonical = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def to_row(record: dict, url: str, columns: list[str]) -> tuple:
    """One bronze row: lineage + every published field as text (absent field -> None)."""
    unknown = sorted(set(record) - set(columns))
    if unknown:
        raise CriticalError(
            f"record {record.get('id')!r} has fields bronze has no column for: {unknown}"
        )
    values = (None if record.get(c) is None else str(record[c]) for c in columns)
    return (url, record_sha(record), *values)


def check_records(records: list[dict], expected: int) -> None:
    """Fail loudly if the extract is not exactly what the API says it should be."""
    if len(records) != expected:
        raise CriticalError(f"fetched {len(records)} records, API count is {expected}")
    ids = [r.get("id") for r in records]
    if any(not i for i in ids):
        raise CriticalError("a record has no id")
    if len(set(ids)) != len(ids):
        raise CriticalError(f"{len(ids) - len(set(ids))} duplicate ids in the extract")


def get_json(session: requests.Session, params: dict) -> tuple[str, bytes, list]:
    try:
        resp = session.get(BASE_URL, params=params, timeout=60)
        resp.raise_for_status()
        data = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise CriticalError(f"request failed for {BASE_URL} {params}: {exc}") from exc
    if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
        raise CriticalError(f"response is not a list of records: {resp.url}")
    return resp.url, resp.content, data


def fetch_count(session: requests.Session) -> int:
    _, _, data = get_json(session, {"$select": "count(*) AS n", "$where": WHERE})
    try:
        return int(data[0]["n"])
    except (IndexError, KeyError, ValueError) as exc:
        raise CriticalError(f"could not read the record count: {data!r}") from exc


def fetch_all(session: requests.Session, save_dir: Path | None) -> list[tuple[str, dict]]:
    """Every record for the filter as (page url, record), paged in a stable order by id."""
    out: list[tuple[str, dict]] = []
    offset = 0
    while True:
        params = {"$where": WHERE, "$order": "id", "$limit": PAGE_SIZE, "$offset": offset}
        url, content, page = get_json(session, params)
        if not page:
            return out
        if save_dir is not None:
            save_dir.mkdir(parents=True, exist_ok=True)
            (save_dir / f"{DATASET_ID}_offset_{offset:06d}.json").write_bytes(content)
        out.extend((url, record) for record in page)
        log.info("page offset=%d: %d records", offset, len(page))
        if len(page) < PAGE_SIZE:
            return out
        offset += PAGE_SIZE


def latest_shas(conn) -> dict[str, str]:
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT DISTINCT ON (id) id, record_sha256 FROM {TABLE} ORDER BY id, loaded_at DESC"
        )
        return dict(cur.fetchall())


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
    """Import quality/cftc_checks.py (the repo is not a package)."""
    spec = importlib.util.spec_from_file_location(
        "cftc_checks", REPO_ROOT / "quality" / "cftc_checks.py"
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
        session = requests.Session()
        expected = fetch_count(session)
        fetched = fetch_all(session, DATA_DIR)
        check_records([record for _, record in fetched], expected)
        rows = {record["id"]: to_row(record, url, columns) for url, record in fetched}
        log.info("fetched %d records, API count %d, %d columns", len(rows), expected, len(columns))

        if args.dry_run:
            log.info("done: %d records parsed (dry run), nothing loaded", len(rows))
            return 0

        conn = connect()
        ensure_table(conn)
        known = latest_shas(conn)
        new_rows = [row for rec_id, row in rows.items() if known.get(rec_id) != row[1]]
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
