"""Quality checks for gold.daily_natgas. Runs automatically inside
gold/jobs/daily_natgas_build.py before it commits; can also be run on its own:

    uv run python quality/daily_natgas_checks.py

Each check logs one line: QUALITY <check> <critical|recoverable> <PASS|WARN|FAIL> <counts>.
Critical checks that fail make the job exit 1; recoverable ones only log.

Checks:
    daily_natgas_days          critical     one row per calendar day from the first day to the
                                            last, no gaps and no repeats
    daily_natgas_recomputed    critical     every value recomputed in Python from the silver
                                            tables (expected_rows below, a second, independent
                                            implementation of the SQL) equals the table
    daily_natgas_weekly_range  recoverable  the highest and lowest daily Henry Hub price inside
                                            each week must equal gold.weekly_natgas.hh_week_high
                                            and hh_week_low (weeks that start before this table
                                            does are left out); a difference means the two
                                            serving tables were built from different loads
                                            (rebuild the older one)
    daily_natgas_no_price      recoverable  weekdays without a Henry Hub price (holidays, and
                                            days EIA published without a value)
    daily_natgas_latest        recoverable  how far the price lags the weather at the end of the
                                            table (the newest rows have one but not the other)
"""

from __future__ import annotations

import logging
import os
import sys
from datetime import date, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TABLE = "gold.daily_natgas"
COLUMNS = ("calendar_day", "hh_price", "wti_price", "hdd", "cdd")

log = logging.getLogger("daily_natgas_checks")

DAYS_SQL = f"""
SELECT COUNT(*), MIN(calendar_day), MAX(calendar_day),
       MAX(calendar_day) - MIN(calendar_day) + 1
FROM {TABLE}
"""
WEEKLY_RANGE_SQL = f"""
SELECT COUNT(*), COUNT(*) FILTER (
           WHERE d.high IS DISTINCT FROM w.hh_week_high OR d.low IS DISTINCT FROM w.hh_week_low
       )
FROM gold.weekly_natgas AS w
CROSS JOIN LATERAL (
    SELECT MAX(x.hh_price) AS high, MIN(x.hh_price) AS low
    FROM {TABLE} AS x
    WHERE x.calendar_day BETWEEN w.week_start AND w.week_ending
) AS d
WHERE w.week_start >= (SELECT MIN(calendar_day) FROM {TABLE})
"""
NO_PRICE_SQL = f"""
SELECT COUNT(*) FILTER (WHERE EXTRACT(ISODOW FROM calendar_day) < 6 AND hh_price IS NULL),
       COUNT(*) FILTER (WHERE EXTRACT(ISODOW FROM calendar_day) < 6)
FROM {TABLE}
WHERE calendar_day <= (SELECT MAX(calendar_day) FROM {TABLE} WHERE hh_price IS NOT NULL)
"""
LATEST_SQL = f"""
SELECT MAX(calendar_day) FILTER (WHERE hh_price IS NOT NULL),
       MAX(calendar_day) FILTER (WHERE hdd IS NOT NULL)
FROM {TABLE}
"""


def expected_rows(prices: dict[tuple[date, str], object], weather: dict[tuple[date, str], tuple]):
    """The table recomputed from silver.

    prices   (price_date, commodity) -> price, from silver.eia_spot_price_daily
    weather  (obs_date, weighting) -> (hdd, cdd), US rows of silver.noaa_degree_days_daily
    """
    weather_days = [day for day, _ in weather]
    if not weather_days:
        return {}
    first = min(weather_days)
    last = max([*weather_days, *(day for day, _ in prices)])
    rows = {}
    day = first
    while day <= last:
        gas = weather.get((day, "gas"))
        population = weather.get((day, "population"))
        rows[day] = {
            "calendar_day": day,
            "hh_price": prices.get((day, "natural_gas")),
            "wti_price": prices.get((day, "wti_crude")),
            "hdd": gas[0] if gas else None,
            "cdd": population[1] if population else None,
        }
        day += timedelta(days=1)
    return rows


def compare(expected: dict[date, dict], actual: dict[date, dict]) -> list[tuple]:
    """(day, column, expected, actual) for every value that differs, missing days included."""
    diffs = []
    for day in sorted(set(expected) | set(actual)):
        if day not in expected or day not in actual:
            diffs.append((day, "calendar_day", day in expected, day in actual))
            continue
        for column in COLUMNS[1:]:
            if expected[day][column] != actual[day][column]:
                diffs.append((day, column, expected[day][column], actual[day][column]))
    return diffs


def read_silver(conn) -> dict:
    with conn.cursor() as cur:
        cur.execute("SELECT price_date, commodity, price FROM silver.eia_spot_price_daily")
        prices = {(day, commodity): price for day, commodity, price in cur.fetchall()}
        cur.execute(
            "SELECT obs_date, weighting, hdd, cdd FROM silver.noaa_degree_days_daily "
            "WHERE location = 'US'"
        )
        weather = {(day, weighting): (hdd, cdd) for day, weighting, hdd, cdd in cur.fetchall()}
    return {"prices": prices, "weather": weather}


def read_gold(conn) -> dict[date, dict]:
    with conn.cursor() as cur:
        cur.execute(f"SELECT {', '.join(COLUMNS)} FROM {TABLE}")
        return {row[0]: dict(zip(COLUMNS, row, strict=True)) for row in cur.fetchall()}


def _report(check: str, severity: str, ok: bool, detail: str) -> None:
    status = "PASS" if ok else ("FAIL" if severity == "critical" else "WARN")
    level = logging.INFO if ok else (logging.ERROR if severity == "critical" else logging.WARNING)
    log.log(level, "QUALITY %s %s %s %s", check, severity, status, detail)


def run_checks(conn) -> int:
    """Run the checks and log one line each. Returns 1 if a critical check failed, else 0."""
    failed = False
    with conn.cursor() as cur:
        cur.execute(DAYS_SQL)
        rows, first, last, span = cur.fetchone()
        ok = rows > 0 and rows == span
        _report(
            "daily_natgas_days",
            "critical",
            ok,
            f"days={rows} expected={span} first={first} last={last}",
        )
        failed |= not ok

    actual = read_gold(conn)
    diffs = compare(expected_rows(**read_silver(conn)), actual)
    _report(
        "daily_natgas_recomputed",
        "critical",
        not diffs,
        f"rows={len(actual)} columns={len(COLUMNS)} values_different={len(diffs)}"
        + (f" first={[str(x) for x in diffs[0]]}" if diffs else ""),
    )
    failed |= bool(diffs)

    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('gold.weekly_natgas')")
        if cur.fetchone()[0] is None:
            _report("daily_natgas_weekly_range", "recoverable", False, "gold.weekly_natgas missing")
        else:
            cur.execute(WEEKLY_RANGE_SQL)
            weeks, different = cur.fetchone()
            _report(
                "daily_natgas_weekly_range",
                "recoverable",
                different == 0,
                f"weeks={weeks} weeks_with_a_different_high_or_low={different}",
            )

        cur.execute(NO_PRICE_SQL)
        no_price, weekdays = cur.fetchone()
        _report(
            "daily_natgas_no_price",
            "recoverable",
            no_price == 0,
            f"weekdays_without_henry_hub_price={no_price} of {weekdays}",
        )

        cur.execute(LATEST_SQL)
        last_price, last_weather = cur.fetchone()
        _report(
            "daily_natgas_latest",
            "recoverable",
            last_price == last_weather,
            f"last_price_day={last_price} last_weather_day={last_weather}",
        )
    return 1 if failed else 0


def main() -> int:
    import psycopg
    from dotenv import load_dotenv

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    load_dotenv(REPO_ROOT / ".env")
    with psycopg.connect(
        host=os.environ["PGHOST"],
        port=os.environ.get("PGPORT", "5432"),
        dbname=os.environ.get("PGDATABASE", "postgres"),
        user=os.environ["PGUSER"],
        password=os.environ["PGPASSWORD"],
        sslmode=os.environ.get("PGSSLMODE", "require"),
    ) as conn:
        return run_checks(conn)


if __name__ == "__main__":
    sys.exit(main())
