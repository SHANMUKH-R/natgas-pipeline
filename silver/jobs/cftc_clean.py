"""bronze.cftc_cot_raw -> silver.cftc_cot_weekly.

Reads the latest loaded version of each CFTC record from bronze, trims the text fields, turns
the published strings into dates and whole numbers, gives each contract a stable label from
its code, estimates the release date, and upserts one row per (report_date, contract_code).

Release date: the feed only has the "as of" date. Normally CFTC publishes on the Friday of the
same week, so that is the default (release_date_basis = 'weekly_schedule'). For the weeks CFTC
published late (government shutdowns in 2013, 2018-19 and 2025, the 2023 reporting outage),
the date comes from silver/reference/cftc_release_overrides.csv, which cites the CFTC notice
for every row (basis 'cftc_notice' or 'cftc_notice_derived').

Usage:
    make run JOB=silver/jobs/cftc_clean.py

Critical (job stops, silver is not changed):
    - a record's contract code is not one we load, or it is not a futures-only record
    - the report date is missing or is not a date
    - a position field (open interest, any long/short/spread) is missing or not a whole number
    - two records describe the same contract and report date
    - the release-override file is malformed, names a report date that is not in the data,
      or gives a release date that is not after its report date
Recoverable (counted and logged, row still written):
    - a change-from-last-week or trader-count field is missing -> NULL (the first report of
      each contract has no previous week to compare with)
    - a text field has stray spaces around it -> trimmed
    - the report date is not a Tuesday (holiday weeks) -> kept; the release date is still the
      Friday of that week unless the override file says otherwise
After loading, all checks in quality/cftc_checks.py run and log their counts.
"""

from __future__ import annotations

import csv
import importlib.util
import logging
import os
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE = "bronze.cftc_cot_raw"
TABLE = "silver.cftc_cot_weekly"
DDL_FILE = REPO_ROOT / "silver" / "tables" / "cftc_cot_weekly.sql"
OVERRIDES_FILE = REPO_ROOT / "silver" / "reference" / "cftc_release_overrides.csv"
DEFAULT_BASIS = "weekly_schedule"
OVERRIDE_BASES = ("cftc_notice", "cftc_notice_derived")
# CFTC contract market code -> project label. Names changed in Feb 2022; codes did not.
COMMODITIES = {"023651": "natural_gas", "067651": "wti_crude"}
# silver column -> bronze field. Position fields must be present and whole numbers.
REQUIRED = {
    "open_interest": "open_interest_all",
    "prod_merc_long": "prod_merc_positions_long",
    "prod_merc_short": "prod_merc_positions_short",
    "swap_long": "swap_positions_long_all",
    "swap_short": "swap__positions_short_all",
    "swap_spread": "swap__positions_spread_all",
    "mm_long": "m_money_positions_long_all",
    "mm_short": "m_money_positions_short_all",
    "mm_spread": "m_money_positions_spread",
    "other_long": "other_rept_positions_long",
    "other_short": "other_rept_positions_short",
    "other_spread": "other_rept_positions_spread",
    "nonrept_long": "nonrept_positions_long_all",
    "nonrept_short": "nonrept_positions_short_all",
}
# These may be missing (first report has no previous week) -> NULL.
OPTIONAL = {
    "chg_open_interest": "change_in_open_interest_all",
    "chg_mm_long": "change_in_m_money_long_all",
    "chg_mm_short": "change_in_m_money_short_all",
    "traders_total": "traders_tot_all",
    "traders_mm_long": "traders_m_money_long_all",
    "traders_mm_short": "traders_m_money_short_all",
}
TEXT_FIELDS = ("id", "cftc_contract_market_code", "market_and_exchange_names")
BRONZE_FIELDS = (
    *TEXT_FIELDS,
    "report_date_as_yyyy_mm_dd",
    "futonly_or_combined",
    *REQUIRED.values(),
    *OPTIONAL.values(),
)
SILVER_COLUMNS = (
    "report_date",
    "release_date_est",
    "release_date_basis",
    "contract_code",
    "commodity",
    "market_name",
    *REQUIRED,
    *OPTIONAL,
    "bronze_id",
)
INT_RE = re.compile(r"^-?[0-9]+$")
TUESDAY, FRIDAY = 1, 4

log = logging.getLogger("cftc_clean")


class CriticalError(Exception):
    """A problem that must stop the job."""


def to_int(raw: str | None) -> int | None:
    """A published whole number -> int; missing or anything else -> None."""
    if raw is None:
        return None
    raw = raw.strip()
    return int(raw) if INT_RE.match(raw) else None


def to_date(raw: str | None) -> date | None:
    """'2026-11-17T00:00:00.000' (or a plain date) -> date; anything else -> None."""
    if raw is None:
        return None
    try:
        return datetime.strptime(raw.strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def release_date(report_date: date) -> date:
    """Normal publication day: the Friday of the report's week (Tuesday + 3 days)."""
    return report_date + timedelta(days=FRIDAY - report_date.weekday())


def parse_overrides(lines) -> dict[date, tuple[date, str]]:
    """Rows of the override file -> {report_date: (release_date, basis)}."""
    overrides: dict[date, tuple[date, str]] = {}
    for n, row in enumerate(csv.DictReader(lines), start=2):
        report, release = to_date(row.get("report_date")), to_date(row.get("release_date"))
        basis = (row.get("basis") or "").strip()
        if report is None or release is None:
            raise CriticalError(f"override file line {n}: bad date in {row!r}")
        if basis not in OVERRIDE_BASES:
            raise CriticalError(f"override file line {n}: unknown basis {basis!r}")
        if not (row.get("source_url") or "").strip():
            raise CriticalError(f"override file line {n}: no source_url")
        if release <= report:
            raise CriticalError(f"override file line {n}: release {release} not after {report}")
        if report in overrides:
            raise CriticalError(f"override file line {n}: {report} is listed twice")
        overrides[report] = (release, basis)
    return overrides


def load_overrides(path: Path = OVERRIDES_FILE) -> dict[date, tuple[date, str]]:
    with path.open(newline="") as f:
        return parse_overrides(f)


def release_for(report_date: date, overrides: dict[date, tuple[date, str]]) -> tuple[date, str]:
    """(release date, basis): CFTC's rescheduled date if there is one, else the Friday rule."""
    return overrides.get(report_date, (release_date(report_date), DEFAULT_BASIS))


def clean_record(rec: dict, issues: Counter, overrides: dict | None = None) -> tuple:
    """One bronze record (field -> text) -> one silver row, in SILVER_COLUMNS order."""
    rec_id = (rec.get("id") or "").strip()
    for field in TEXT_FIELDS:
        value = rec.get(field)
        if value is not None and value != value.strip():
            issues[f"trimmed:{field}"] += 1

    code = (rec.get("cftc_contract_market_code") or "").strip()
    if code not in COMMODITIES:
        raise CriticalError(f"record {rec_id!r}: contract code {code!r} is not one we load")
    kind = (rec.get("futonly_or_combined") or "").strip()
    if kind != "FutOnly":
        raise CriticalError(f"record {rec_id!r}: not a futures-only record ({kind!r})")
    report_date = to_date(rec.get("report_date_as_yyyy_mm_dd"))
    if report_date is None:
        raise CriticalError(
            f"record {rec_id!r}: bad report date {rec.get('report_date_as_yyyy_mm_dd')!r}"
        )
    if report_date.weekday() != TUESDAY:
        issues["report_date_not_tuesday"] += 1

    required = []
    for field in REQUIRED.values():
        value = to_int(rec.get(field))
        if value is None:
            raise CriticalError(
                f"record {rec_id!r}: {field} = {rec.get(field)!r} is not a whole number"
            )
        required.append(value)
    optional = []
    for column, field in OPTIONAL.items():
        value = to_int(rec.get(field))
        if value is None:
            issues[f"null:{column}"] += 1
        optional.append(value)

    released, basis = release_for(report_date, overrides or {})
    issues[f"release_basis:{basis}"] += 1
    return (
        report_date,
        released,
        basis,
        code,
        COMMODITIES[code],
        (rec.get("market_and_exchange_names") or "").strip(),
        *required,
        *optional,
        rec_id,
    )


def build_rows(records: list[dict], overrides: dict | None = None) -> tuple[list[tuple], Counter]:
    """Clean every record; fail on a duplicate contract + date or an unmatched override."""
    overrides = overrides or {}
    issues: Counter = Counter()
    rows = [clean_record(rec, issues, overrides) for rec in records]
    keys = Counter((row[0], row[3]) for row in rows)
    dupes = sorted(key for key, n in keys.items() if n > 1)
    if dupes:
        raise CriticalError(f"{len(dupes)} duplicate (report_date, contract_code): {dupes[:3]}")
    unmatched = sorted(set(overrides) - {row[0] for row in rows})
    if unmatched:
        raise CriticalError(
            f"override file has {len(unmatched)} report dates that are not in the data: "
            f"{[str(d) for d in unmatched[:3]]}"
        )
    return sorted(rows, key=lambda row: (row[0], row[3])), issues


def read_latest_records(conn) -> list[dict]:
    """The latest loaded version of each bronze record, only the fields silver needs."""
    cols = ", ".join(BRONZE_FIELDS)
    with conn.cursor() as cur:
        cur.execute(f"SELECT DISTINCT ON (id) {cols} FROM {SOURCE} ORDER BY id, loaded_at DESC")
        return [dict(zip(BRONZE_FIELDS, row, strict=True)) for row in cur]


def upsert(conn, rows: list[tuple]) -> None:
    cols = ", ".join(SILVER_COLUMNS)
    updates = ", ".join(
        f"{c} = EXCLUDED.{c}" for c in SILVER_COLUMNS if c not in ("report_date", "contract_code")
    )
    with conn.cursor() as cur:
        cur.execute(DDL_FILE.read_text())
        cur.execute(
            f"CREATE TEMP TABLE cftc_stage (LIKE {TABLE} INCLUDING DEFAULTS) ON COMMIT DROP"
        )
        with cur.copy(f"COPY cftc_stage ({cols}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)
        cur.execute(
            f"""
            INSERT INTO {TABLE} ({cols})
            SELECT {cols} FROM cftc_stage
            ON CONFLICT (report_date, contract_code) DO UPDATE SET
                {updates}, updated_at = NOW()
            """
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
    """Import quality/cftc_checks.py (the repo is not a package)."""
    spec = importlib.util.spec_from_file_location(
        "cftc_checks", REPO_ROOT / "quality" / "cftc_checks.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    with connect() as conn:
        records = read_latest_records(conn)
        if not records:
            log.error("CRITICAL %s is empty -- run bronze/jobs/cftc_ingest.py first", SOURCE)
            return 1
        try:
            rows, issues = build_rows(records, load_overrides())
        except CriticalError as exc:
            log.error("CRITICAL %s -- job stopped, silver unchanged", exc)
            return 1
        for issue, n in sorted(issues.items()):
            if issue.startswith("release_basis:"):
                log.info("%s: %d rows", issue, n)
            else:
                log.warning("RECOVERABLE %s: %d rows", issue, n)
        upsert(conn, rows)
        log.info("done: %d rows upserted from %d bronze records", len(rows), len(records))
        return load_checks().run_checks(conn, include_silver=True)


if __name__ == "__main__":
    sys.exit(main())
