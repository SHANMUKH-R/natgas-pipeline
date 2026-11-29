"""silver.eia_storage_weekly + silver.cftc_cot_weekly + silver.eia_spot_price_daily
-> silver.calendar_weekly (the shared weekly calendar).

One row per Saturday..Friday week from 2010-01-01 to the last finished week (the latest Friday
before the run date; an unfinished week gets no row, and one left by an earlier run is
removed). For each week it records when each
source published its data about that week, and which data was already public by the week's
close, so gold tables can join without look-ahead. Creates the table first if it is missing
(runs silver/tables/calendar_weekly.sql, which is safe to re-run).

Usage:
    make run JOB=silver/jobs/calendar_build.py

Timing rules (all US Eastern time; the "close" is the 2:30 PM NYMEX natural gas settle):
    EIA storage   released 10:30 AM on release_date_est -> public at that day's close
    CFTC COT      released 3:30 PM on release_date_est  -> public from the next day
    NOAA weather  files update about 3 AM with data through two days earlier
                  (checked against the live 2026 files on 2026-11-29)
Our price so far is the EIA Henry Hub spot price, which trades mostly in the morning, not at
the futures settle; so in the weeks when EIA released storage on a Friday, that Friday's spot
price may be set before the report counted as "known" for the week.

Critical (job stops, silver is not changed):
    - silver.eia_storage_weekly or silver.cftc_cot_weekly is empty
    - a storage or CFTC release date is not after the date it reports on
    - two CFTC natural gas reports have their "as of" day in the same week
Recoverable (logged, row still written):
    - a week with no storage week, no CFTC report or no price day loaded (NULL)
    - a week whose known storage week / CFTC report is not the usual one (holidays, shutdowns)
After loading, all checks in quality/calendar_checks.py run and log their counts.
"""

from __future__ import annotations

import bisect
import importlib.util
import logging
import os
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TABLE = "silver.calendar_weekly"
DDL_FILE = REPO_ROOT / "silver" / "tables" / "calendar_weekly.sql"
FIRST_WEEK = date(2010, 1, 1)  # a Friday: the first EIA storage week the project uses
WEATHER_LAG_DAYS = 2  # NOAA day d is public by ~3 AM ET on d + 2
WITHDRAWAL_MONTHS = {11, 12, 1, 2, 3}
NG_CONTRACT = "023651"
COLUMNS = (
    "week_ending",
    "week_start",
    "week_of_year",
    "gas_season",
    "price_close_date",
    "storage_release_date",
    "storage_release_basis",
    "cftc_report_date",
    "cftc_release_date",
    "cftc_release_basis",
    "weather_release_date_est",
    "known_storage_week",
    "known_cftc_report",
    "known_weather_through",
)

log = logging.getLogger("calendar_build")


class CriticalError(Exception):
    """A problem that must stop the job."""


def week_ending_for(day: date) -> date:
    """The Friday that ends the Saturday..Friday week containing `day`."""
    return day + timedelta(days=(4 - day.weekday()) % 7)


def fridays(start: date, end: date) -> list[date]:
    """Every week_ending from the week containing `start` to the week containing `end`."""
    first, last = week_ending_for(start), week_ending_for(end)
    return [first + timedelta(weeks=i) for i in range((last - first).days // 7 + 1)]


def last_finished_week(today: date) -> date:
    """The latest Friday strictly before `today` (on a Friday, that day's close is not past)."""
    return today - timedelta(days=(today.weekday() - 4) % 7 or 7)


def gas_season(week_ending: date) -> str:
    return "withdrawal" if week_ending.month in WITHDRAWAL_MONTHS else "injection"


class KnownAsOf:
    """Latest `as_of` date among records released by a given day (released <= day)."""

    def __init__(self, records: list[tuple[date, date]]):  # (as_of, released)
        records = sorted(records, key=lambda r: r[1])
        self.released = [r[1] for r in records]
        self.best: list[date] = []
        for as_of, _ in records:
            self.best.append(max(as_of, self.best[-1]) if self.best else as_of)

    def latest(self, day: date) -> date | None:
        i = bisect.bisect_right(self.released, day)
        return self.best[i - 1] if i else None


def build_rows(
    weeks: list[date],
    storage: list[tuple[date, date, str]],  # (week_ending, release_date_est, basis)
    cftc: list[tuple[date, date, str]],  # (report_date, release_date_est, basis)
    price_days: list[date],
) -> tuple[list[tuple], Counter]:
    """One calendar row per week. Pure function: no database access."""
    issues: Counter = Counter()
    for as_of, released, _ in storage + cftc:
        if released <= as_of:
            raise CriticalError(f"release {released} is not after {as_of}")

    storage_by_week = {w: (r, b) for w, r, b in storage}
    cftc_by_week: dict[date, tuple[date, date, str]] = {}
    for report, released, basis in cftc:
        week = week_ending_for(report)
        if week in cftc_by_week:
            raise CriticalError(
                f"two CFTC reports in week {week}: {cftc_by_week[week][0]}, {report}"
            )
        cftc_by_week[week] = (report, released, basis)
    last_price: dict[date, date] = {}
    for day in price_days:
        week = week_ending_for(day)
        last_price[week] = max(day, last_price.get(week, day))

    storage_known = KnownAsOf([(w, r) for w, r, _ in storage])
    # CFTC releases after the close, so on day d only releases up to d - 1 are public.
    cftc_known = KnownAsOf([(rep, rel) for rep, rel, _ in cftc])

    rows = []
    for week in weeks:
        s_release, s_basis = storage_by_week.get(week, (None, None))
        c_report, c_release, c_basis = cftc_by_week.get(week, (None, None, None))
        known_storage = storage_known.latest(week)
        known_cftc = cftc_known.latest(week - timedelta(days=1))
        if s_release is None:
            issues["week_without_storage"] += 1
        if c_report is None:
            issues["week_without_cftc_report"] += 1
        if week not in last_price:
            issues["week_without_price_day"] += 1
        if known_storage is not None and known_storage != week - timedelta(days=7):
            issues["known_storage_not_previous_week"] += 1
        if known_cftc is not None and known_cftc != week - timedelta(days=10):
            issues["known_cftc_not_previous_tuesday"] += 1
        rows.append(
            (
                week,
                week - timedelta(days=6),
                week.isocalendar().week,
                gas_season(week),
                last_price.get(week),
                s_release,
                s_basis,
                c_report,
                c_release,
                c_basis,
                week + timedelta(days=WEATHER_LAG_DAYS),
                known_storage,
                known_cftc,
                week - timedelta(days=WEATHER_LAG_DAYS),
            )
        )
    return rows, issues


def read_sources(conn) -> tuple[list, list, list]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT week_ending, release_date_est, release_date_basis "
            "FROM silver.eia_storage_weekly WHERE region = 'lower_48'"
        )
        storage = cur.fetchall()
        cur.execute(
            "SELECT report_date, release_date_est, release_date_basis "
            "FROM silver.cftc_cot_weekly WHERE contract_code = %s",
            (NG_CONTRACT,),
        )
        cftc = cur.fetchall()
        cur.execute(
            "SELECT price_date FROM silver.eia_spot_price_daily "
            "WHERE commodity = 'natural_gas' AND price IS NOT NULL"
        )
        prices = [r[0] for r in cur.fetchall()]
    return storage, cftc, prices


def upsert(conn, rows: list[tuple]) -> None:
    cols = ", ".join(COLUMNS)
    updates = ",\n                ".join(f"{c} = EXCLUDED.{c}" for c in COLUMNS[1:])
    with conn.cursor() as cur:
        cur.execute(DDL_FILE.read_text())
        cur.execute(
            f"CREATE TEMP TABLE calendar_stage (LIKE {TABLE} INCLUDING DEFAULTS) ON COMMIT DROP"
        )
        with cur.copy(f"COPY calendar_stage ({cols}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)
        cur.execute(
            f"""
            INSERT INTO {TABLE} ({cols})
            SELECT {cols} FROM calendar_stage
            ON CONFLICT (week_ending) DO UPDATE SET
                {updates},
                updated_at = NOW()
            """
        )
        # A week after the last finished one (e.g. written by an older run) is not finished
        # yet: remove it so no row has known_weather_through in the future. Own table only.
        cur.execute(f"DELETE FROM {TABLE} WHERE week_ending > %s", (rows[-1][0],))
        if cur.rowcount:
            log.info("removed %d unfinished week(s) after %s", cur.rowcount, rows[-1][0])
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
    """Import quality/calendar_checks.py (the repo is not a package)."""
    spec = importlib.util.spec_from_file_location(
        "calendar_checks", REPO_ROOT / "quality" / "calendar_checks.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    with connect() as conn:
        storage, cftc, prices = read_sources(conn)
        if not storage or not cftc:
            log.error("CRITICAL storage or CFTC silver table is empty -- run their jobs first")
            return 1
        try:
            weeks = fridays(FIRST_WEEK, last_finished_week(date.today()))
            rows, issues = build_rows(weeks, storage, cftc, prices)
        except CriticalError as exc:
            log.error("CRITICAL %s -- job stopped, silver unchanged", exc)
            return 1
        for issue, n in sorted(issues.items()):
            log.warning("recoverable %s: %d weeks", issue, n)
        upsert(conn, rows)
        log.info("done: %d weeks upserted (%s to %s)", len(rows), rows[0][0], rows[-1][0])
        return load_checks().run_checks(conn)


if __name__ == "__main__":
    sys.exit(main())
