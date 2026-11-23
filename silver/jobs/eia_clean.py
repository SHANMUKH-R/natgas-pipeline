"""bronze.eia_series_raw -> silver.eia_spot_price_daily and silver.eia_storage_weekly.

Reads the latest loaded version of each EIA record from bronze, trims the text, turns the
published period into a date and the published value into a number, gives each series a
stable label, estimates the storage release date, and upserts
    silver.eia_spot_price_daily  one row per (price_date, commodity)
    silver.eia_storage_weekly    one row per (week_ending, region)
Both tables are written in one transaction.

Release date (storage): the feed only has the week-ending date. EIA publishes the weekly
storage report on the Thursday after the week ends, so release_date_est is the first Thursday
after week_ending (release_date_basis = 'weekly_schedule'). Holiday weeks, when EIA moves the
report by a day, are not corrected yet.

Usage:
    make run JOB=silver/jobs/eia_clean.py

Critical (job stops, silver is not changed):
    - a record's series is not one we load
    - the period is missing or is not a YYYY-MM-DD date
    - a value is present but is not a number
    - the unit is not the one expected for the series (EIA changed what the number means)
    - two records describe the same series and period
Recoverable (counted and logged, row still written):
    - a value is missing -> NULL
    - a negative price (WTI on 2020-04-20) -> kept as published
    - a storage week that does not end on a Friday -> kept; the release date is still the
      first Thursday after it
    - a text field has stray spaces around it -> trimmed
After loading, all checks in quality/eia_checks.py run and log their counts.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE = "bronze.eia_series_raw"
PRICE_TABLE = "silver.eia_spot_price_daily"
STORAGE_TABLE = "silver.eia_storage_weekly"
DDL_FILES = {
    PRICE_TABLE: REPO_ROOT / "silver" / "tables" / "eia_spot_price_daily.sql",
    STORAGE_TABLE: REPO_ROOT / "silver" / "tables" / "eia_storage_weekly.sql",
}
# EIA series id -> (project label, unit text EIA publishes)
PRICE_SERIES = {"RNGWHHD": ("natural_gas", "$/MMBTU"), "RWTC": ("wti_crude", "$/BBL")}
STORAGE_SERIES = {"NW2_EPG0_SWO_R48_BCF": ("lower_48", "BCF")}
BRONZE_FIELDS = ("series", "period", "value", "units")
COLUMNS = {
    PRICE_TABLE: ("price_date", "commodity", "series_id", "price", "unit"),
    STORAGE_TABLE: (
        "week_ending",
        "region",
        "series_id",
        "working_gas_bcf",
        "release_date_est",
        "release_date_basis",
        "unit",
    ),
}
KEYS = {PRICE_TABLE: ("price_date", "commodity"), STORAGE_TABLE: ("week_ending", "region")}
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
NUM_RE = re.compile(r"^-?[0-9]+(\.[0-9]+)?$")
THURSDAY, FRIDAY = 3, 4
BASIS = "weekly_schedule"

log = logging.getLogger("eia_clean")


class CriticalError(Exception):
    """A problem that must stop the job."""


def to_date(raw: str | None) -> date | None:
    """'2026-11-17' -> date; missing or anything else -> None."""
    raw = (raw or "").strip()
    if not DATE_RE.match(raw):
        return None
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        return None


def to_number(raw: str | None) -> Decimal | None:
    """A published number -> Decimal; missing or blank -> None; anything else is critical."""
    raw = (raw or "").strip()
    if not raw:
        return None
    if not NUM_RE.match(raw):
        raise ValueError(raw)
    return Decimal(raw)


def release_date(week_ending: date) -> date:
    """Normal publication day: the first Thursday after the week ends (Friday + 6 days)."""
    return week_ending + timedelta(days=(THURSDAY - week_ending.weekday()) % 7 or 7)


def clean_record(rec: dict, issues: Counter) -> tuple[str, tuple]:
    """One bronze record (field -> text) -> (target table, silver row in COLUMNS order)."""
    for field in BRONZE_FIELDS:
        value = rec.get(field)
        if value is not None and value != value.strip():
            issues[f"trimmed:{field}"] += 1

    series = (rec.get("series") or "").strip()
    if series not in PRICE_SERIES and series not in STORAGE_SERIES:
        raise CriticalError(f"series {series!r} is not one we load")
    period = to_date(rec.get("period"))
    if period is None:
        raise CriticalError(f"{series}: bad period {rec.get('period')!r}")
    try:
        value = to_number(rec.get("value"))
    except ValueError:
        raise CriticalError(
            f"{series} {period}: value {rec.get('value')!r} is not a number"
        ) from None
    if value is None:
        issues[f"null_value:{series}"] += 1
    unit = (rec.get("units") or "").strip()

    if series in PRICE_SERIES:
        commodity, expected_unit = PRICE_SERIES[series]
        if unit != expected_unit:
            raise CriticalError(f"{series} {period}: unit {unit!r}, expected {expected_unit!r}")
        if value is not None and value < 0:
            issues[f"negative_price:{commodity}"] += 1
        return PRICE_TABLE, (period, commodity, series, value, unit)

    region, expected_unit = STORAGE_SERIES[series]
    if unit != expected_unit:
        raise CriticalError(f"{series} {period}: unit {unit!r}, expected {expected_unit!r}")
    if period.weekday() != FRIDAY:
        issues["week_ending_not_friday"] += 1
    return STORAGE_TABLE, (period, region, series, value, release_date(period), BASIS, unit)


def build_rows(records: list[dict]) -> tuple[dict[str, list[tuple]], Counter]:
    """Clean every record; fail on two records for the same series and period."""
    issues: Counter = Counter()
    rows: dict[str, list[tuple]] = {PRICE_TABLE: [], STORAGE_TABLE: []}
    for rec in records:
        table, row = clean_record(rec, issues)
        rows[table].append(row)
    for table, data in rows.items():
        keys = Counter(row[:2] for row in data)
        dupes = sorted(key for key, n in keys.items() if n > 1)
        if dupes:
            raise CriticalError(f"{table}: {len(dupes)} duplicate keys, e.g. {dupes[0]}")
        data.sort(key=lambda row: row[:2])
    return rows, issues


def read_latest_records(conn) -> list[dict]:
    """The latest loaded version of each bronze record, only the fields silver needs."""
    cols = ", ".join(BRONZE_FIELDS)
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT DISTINCT ON (series, period) {cols} FROM {SOURCE} "
            "ORDER BY series, period, loaded_at DESC"
        )
        return [dict(zip(BRONZE_FIELDS, row, strict=True)) for row in cur]


def upsert(conn, rows: dict[str, list[tuple]]) -> None:
    """Both tables in one transaction (temp stage + ON CONFLICT, never DROP)."""
    with conn.cursor() as cur:
        for table, ddl_file in DDL_FILES.items():
            cur.execute(ddl_file.read_text())
            stage = table.split(".")[1] + "_stage"
            cols = ", ".join(COLUMNS[table])
            keys = ", ".join(KEYS[table])
            updates = ", ".join(
                f"{c} = EXCLUDED.{c}" for c in COLUMNS[table] if c not in KEYS[table]
            )
            cur.execute(
                f"CREATE TEMP TABLE {stage} (LIKE {table} INCLUDING DEFAULTS) ON COMMIT DROP"
            )
            with cur.copy(f"COPY {stage} ({cols}) FROM STDIN") as copy:
                for row in rows[table]:
                    copy.write_row(row)
            cur.execute(
                f"INSERT INTO {table} ({cols}) SELECT {cols} FROM {stage} "
                f"ON CONFLICT ({keys}) DO UPDATE SET {updates}, updated_at = NOW()"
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
    """Import quality/eia_checks.py (the repo is not a package)."""
    spec = importlib.util.spec_from_file_location(
        "eia_checks", REPO_ROOT / "quality" / "eia_checks.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    with connect() as conn:
        records = read_latest_records(conn)
        if not records:
            log.error("CRITICAL %s is empty -- run bronze/jobs/eia_ingest.py first", SOURCE)
            return 1
        try:
            rows, issues = build_rows(records)
        except CriticalError as exc:
            log.error("CRITICAL %s -- job stopped, silver unchanged", exc)
            return 1
        for issue, n in sorted(issues.items()):
            log.warning("RECOVERABLE %s: %d rows", issue, n)
        upsert(conn, rows)
        log.info(
            "done: %d price rows and %d storage rows upserted from %d bronze records",
            len(rows[PRICE_TABLE]),
            len(rows[STORAGE_TABLE]),
            len(records),
        )
        return load_checks().run_checks(conn, include_silver=True)


if __name__ == "__main__":
    sys.exit(main())
