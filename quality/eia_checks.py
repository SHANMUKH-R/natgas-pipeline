"""Quality checks for the EIA prices and storage. Runs automatically at the end of
bronze/jobs/eia_ingest.py (bronze checks) and silver/jobs/eia_clean.py (all checks);
can also be run on its own:

    uv run python quality/eia_checks.py

Each check logs one line: QUALITY <check> <critical|recoverable> <PASS|WARN|FAIL> <counts>.
Critical checks that fail make the job exit 1; recoverable ones only log.

Checks (all on the latest loaded version of each bronze record):
    eia_bronze_keys       critical     all three series are loaded; every record has a series we
                                       load and a YYYY-MM-DD period
    eia_values_numeric    critical     every value that is present is a number
    eia_units             critical     each series has the one unit we expect
    eia_missing_values    recoverable  records published without a value (NULL in silver)
    eia_value_range       recoverable  lowest and highest value per series; negative prices
    eia_price_jumps       recoverable  days where a price moved more than 50% from the day before
    eia_daily_gaps        recoverable  weekdays with no row (holidays, sparse early years), rows
                                       on weekends, and where the last gap over 5 days ends
    eia_storage_weeks     recoverable  weeks not ending on a Friday; weeks not 7 days apart
    eia_freshness         recoverable  last period per series and how many days old it is
    eia_silver_rowcount   critical     silver has exactly one row per bronze record, with the
                                       same number of missing values, and no row bronze lacks
    eia_release_basis     recoverable  how each storage release date was set: the normal Thursday
                                       rule, or a date EIA moved the report to (holiday weeks),
                                       and how many of those were after the normal Thursday
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
# series id -> unit text EIA publishes
PRICE_UNITS = {"RNGWHHD": "$/MMBTU", "RWTC": "$/BBL"}
STORAGE_UNITS = {"NW2_EPG0_SWO_R48_BCF": "BCF"}
UNITS = {**PRICE_UNITS, **STORAGE_UNITS}
NUMBER = r"^-?[0-9]+(\.[0-9]+)?$"

log = logging.getLogger("eia_checks")

_all = ", ".join(f"'{s}'" for s in UNITS)
_prices = ", ".join(f"'{s}'" for s in PRICE_UNITS)
_storage = ", ".join(f"'{s}'" for s in STORAGE_UNITS)

# Latest loaded version of each bronze record.
LATEST_CTE = """
WITH latest AS (
    SELECT DISTINCT ON (series, period) *
    FROM bronze.eia_series_raw
    ORDER BY series ASC, period ASC, loaded_at DESC
)
"""

KEYS_SQL = (
    LATEST_CTE
    + f"""
SELECT
    (SELECT COUNT(*) FROM latest) AS n_records,
    (SELECT COUNT(DISTINCT BTRIM(series)) FROM latest WHERE BTRIM(series) IN ({_all}))
        AS n_series,
    (
        SELECT COUNT(*) FROM latest
        WHERE series IS NULL OR BTRIM(series) NOT IN ({_all})
    ) AS bad_series,
    (
        SELECT COUNT(*) FROM latest
        WHERE period IS NULL OR BTRIM(period) !~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}$'
    ) AS bad_period
"""
)

VALUES_SQL = (
    LATEST_CTE
    + f"""
SELECT
    BTRIM(series) AS series,
    COUNT(*) AS n_records,
    COUNT(*) FILTER (WHERE value IS NULL OR BTRIM(value) = '') AS missing,
    COUNT(*) FILTER (
        WHERE value IS NOT NULL AND BTRIM(value) <> '' AND BTRIM(value) !~ '{NUMBER}'
    ) AS not_numeric,
    MIN(BTRIM(period)) AS first_period,
    MAX(BTRIM(period)) AS last_period,
    CURRENT_DATE - MAX(BTRIM(period))::DATE AS days_old,
    STRING_AGG(DISTINCT COALESCE(BTRIM(units), '<none>'), ' | ') AS units
FROM latest
GROUP BY BTRIM(series)
ORDER BY series
"""
)

# Typed view of the records that have a value (only run once eia_values_numeric passes).
TYPED_CTE = (
    LATEST_CTE
    + """
, typed AS (
    SELECT
        BTRIM(series) AS series,
        BTRIM(period)::DATE AS day,
        BTRIM(value)::NUMERIC AS val
    FROM latest
    WHERE value IS NOT NULL AND BTRIM(value) <> ''
),
stepped AS (
    SELECT
        series,
        day,
        val,
        LAG(val) OVER (PARTITION BY series ORDER BY day) AS prev_val,
        day - LAG(day) OVER (PARTITION BY series ORDER BY day) AS step
    FROM typed
)
"""
)

RANGE_SQL = (
    TYPED_CTE
    + """
SELECT
    series,
    MIN(val) AS lowest,
    (ARRAY_AGG(day::TEXT ORDER BY val ASC, day ASC))[1] AS lowest_on,
    MAX(val) AS highest,
    (ARRAY_AGG(day::TEXT ORDER BY val DESC, day ASC))[1] AS highest_on,
    COUNT(*) FILTER (WHERE val < 0) AS negative,
    COUNT(*) FILTER (WHERE val = 0) AS zero
FROM typed
GROUP BY series
ORDER BY series
"""
)

JUMPS_SQL = (
    TYPED_CTE
    + f"""
SELECT
    series,
    COUNT(*) FILTER (WHERE prev_val > 0 AND ABS(val - prev_val) / prev_val > 0.5) AS jumps,
    STRING_AGG(day::TEXT, ' ' ORDER BY day)
        FILTER (WHERE prev_val > 0 AND ABS(val - prev_val) / prev_val > 0.5) AS jump_days
FROM stepped
WHERE series IN ({_prices})
GROUP BY series
ORDER BY series
"""
)

DAILY_GAPS_SQL = (
    LATEST_CTE
    + f"""
, days AS (
    SELECT
        BTRIM(series) AS series,
        BTRIM(period)::DATE AS day
    FROM latest
    WHERE BTRIM(series) IN ({_prices})
),
spans AS (
    SELECT
        series,
        MIN(day) AS first_day,
        MAX(day) AS last_day,
        COUNT(*) FILTER (WHERE EXTRACT(ISODOW FROM day) > 5) AS weekend_rows
    FROM days
    GROUP BY series
),
steps AS (
    SELECT
        series,
        day,
        day - LAG(day) OVER (PARTITION BY series ORDER BY day) AS step
    FROM days
)
SELECT
    s.series,
    s.weekend_rows,
    (SELECT COUNT(*) FROM steps AS st WHERE st.series = s.series AND st.step > 5)
        AS gaps_over_5_days,
    (SELECT MAX(st.day)::TEXT FROM steps AS st WHERE st.series = s.series AND st.step > 5)
        AS last_long_gap_ends,
    (
        SELECT COUNT(*)
        FROM GENERATE_SERIES(s.first_day, s.last_day, INTERVAL '1 day') AS g (day)
        WHERE EXTRACT(ISODOW FROM g.day) <= 5
            AND NOT EXISTS (
                SELECT 1 FROM days AS d WHERE d.series = s.series AND d.day = g.day::DATE
            )
    ) AS weekdays_without_row,
    (SELECT MAX(st.step) FROM steps AS st WHERE st.series = s.series) AS longest_gap_days
FROM spans AS s
ORDER BY s.series
"""
)

STORAGE_SQL = (
    LATEST_CTE
    + f"""
, weeks AS (
    SELECT BTRIM(period)::DATE AS day
    FROM latest
    WHERE BTRIM(series) IN ({_storage})
),
steps AS (
    SELECT
        day,
        day - LAG(day) OVER (ORDER BY day) AS step
    FROM weeks
)
SELECT
    COUNT(*) AS n_weeks,
    COUNT(*) FILTER (WHERE EXTRACT(ISODOW FROM day) <> 5) AS not_friday,
    COUNT(*) FILTER (WHERE step <> 7) AS not_7_days,
    COUNT(*) FILTER (WHERE step > 7) AS missing_weeks
FROM steps
"""
)

SILVER_SQL = (
    LATEST_CTE
    + f"""
, expected AS (
    SELECT
        COUNT(*) FILTER (WHERE BTRIM(series) IN ({_prices})) AS n_price,
        COUNT(*) FILTER (WHERE BTRIM(series) IN ({_storage})) AS n_storage,
        COUNT(*) FILTER (WHERE value IS NULL OR BTRIM(value) = '') AS n_null
    FROM latest
),
actual AS (
    SELECT
        (SELECT COUNT(*) FROM silver.eia_spot_price_daily) AS n_price,
        (SELECT COUNT(*) FROM silver.eia_storage_weekly) AS n_storage,
        (SELECT COUNT(*) FROM silver.eia_spot_price_daily WHERE price IS NULL)
        + (SELECT COUNT(*) FROM silver.eia_storage_weekly WHERE working_gas_bcf IS NULL)
            AS n_null
),
orphans AS (
    SELECT
        (
            SELECT COUNT(*) FROM silver.eia_spot_price_daily AS s
            WHERE NOT EXISTS (
                SELECT 1 FROM latest AS l
                WHERE BTRIM(l.series) = s.series_id AND BTRIM(l.period) = s.price_date::TEXT
            )
        )
        + (
            SELECT COUNT(*) FROM silver.eia_storage_weekly AS s
            WHERE NOT EXISTS (
                SELECT 1 FROM latest AS l
                WHERE BTRIM(l.series) = s.series_id AND BTRIM(l.period) = s.week_ending::TEXT
            )
        ) AS n
)
SELECT e.n_price, a.n_price, e.n_storage, a.n_storage, e.n_null, a.n_null, o.n
FROM expected AS e CROSS JOIN actual AS a CROSS JOIN orphans AS o
"""
)

RELEASE_SQL = """
SELECT
    release_date_basis,
    COUNT(*) AS n_weeks,
    COUNT(*) FILTER (WHERE release_date_est - week_ending > 6) AS after_thursday,
    COUNT(*) FILTER (WHERE release_date_est - week_ending < 6) AS before_thursday,
    MAX(release_date_est - week_ending) AS max_days_after
FROM silver.eia_storage_weekly
GROUP BY release_date_basis
ORDER BY release_date_basis
"""


def _report(check: str, severity: str, ok: bool, detail: str) -> None:
    status = "PASS" if ok else ("FAIL" if severity == "critical" else "WARN")
    level = logging.INFO if ok else (logging.ERROR if severity == "critical" else logging.WARNING)
    log.log(level, "QUALITY %s %s %s %s", check, severity, status, detail)


def run_checks(conn, include_silver: bool = True) -> int:
    """Run the checks and log one line each. Returns 1 if a critical check failed, else 0."""
    failed = False
    with conn.cursor() as cur:
        cur.execute(KEYS_SQL)
        n_records, n_series, bad_series, bad_period = cur.fetchone()
        ok = n_series == len(UNITS) and bad_series == bad_period == 0
        _report(
            "eia_bronze_keys",
            "critical",
            ok,
            f"records={n_records} series_loaded={n_series} of {len(UNITS)} "
            f"bad_series={bad_series} bad_period={bad_period}",
        )
        if not ok:
            return 1  # the remaining checks cast these fields and would only raise

        cur.execute(VALUES_SQL)
        stats = cur.fetchall()
        not_numeric = sum(row[3] for row in stats)
        _report(
            "eia_values_numeric",
            "critical",
            not_numeric == 0,
            " ".join(f"{series}={n - missing - bad}/{n}" for series, n, missing, bad, *_ in stats)
            + f" not_a_number={not_numeric}",
        )
        failed |= not_numeric != 0

        wrong_units = [(row[0], row[7]) for row in stats if row[7] != UNITS[row[0]]]
        _report(
            "eia_units",
            "critical",
            not wrong_units,
            " ".join(f"{row[0]}=[{row[7]}]" for row in stats),
        )
        failed |= bool(wrong_units)

        _report(
            "eia_missing_values",
            "recoverable",
            all(row[2] == 0 for row in stats),
            " ".join(f"{series}={missing}/{n}" for series, n, missing, *_ in stats),
        )

        if not_numeric == 0:  # the queries below cast the values
            cur.execute(RANGE_SQL)
            ranges = cur.fetchall()
            _report(
                "eia_value_range",
                "recoverable",
                all(negative == 0 and zero == 0 for *_, negative, zero in ranges),
                "; ".join(
                    f"{series} low={low} on {low_on} high={high} on {high_on} "
                    f"negative={negative} zero={zero}"
                    for series, low, low_on, high, high_on, negative, zero in ranges
                ),
            )

            cur.execute(JUMPS_SQL)
            jumps = cur.fetchall()
            _report(
                "eia_price_jumps",
                "recoverable",
                all(n == 0 for _, n, _ in jumps),
                "; ".join(
                    f"{series} moves_over_50pct={n}" + (f" [{days[:120]}]" if days else "")
                    for series, n, days in jumps
                ),
            )

        cur.execute(DAILY_GAPS_SQL)
        gaps = cur.fetchall()
        _report(
            "eia_daily_gaps",
            "recoverable",
            all(weekend == 0 and missing == 0 for _, weekend, _, _, missing, _ in gaps),
            "; ".join(
                f"{series} weekdays_without_row={missing} weekend_rows={weekend} "
                f"longest_gap_days={longest} gaps_over_5_days={long_gaps} "
                f"last_gap_over_5_days_ends={long_gap_end}"
                for series, weekend, long_gaps, long_gap_end, missing, longest in gaps
            ),
        )

        cur.execute(STORAGE_SQL)
        n_weeks, not_friday, not_7, missing_weeks = cur.fetchone()
        _report(
            "eia_storage_weeks",
            "recoverable",
            not_friday == 0 and not_7 == 0,
            f"weeks={n_weeks} not_friday={not_friday} steps_not_7_days={not_7} "
            f"missing_weeks={missing_weeks}",
        )

        _report(
            "eia_freshness",
            "recoverable",
            all(days_old <= 14 for *_, days_old, _ in stats),
            "; ".join(
                f"{series} {first}..{last} ({days_old} days old)"
                for series, _, _, _, first, last, days_old, _ in stats
            ),
        )

        if include_silver:
            cur.execute(SILVER_SQL)
            e_price, a_price, e_storage, a_storage, e_null, a_null, orphans = cur.fetchone()
            ok = e_price == a_price and e_storage == a_storage and e_null == a_null and orphans == 0
            _report(
                "eia_silver_rowcount",
                "critical",
                ok,
                f"bronze_price_records={e_price} silver_price_rows={a_price} "
                f"bronze_storage_records={e_storage} silver_storage_rows={a_storage} "
                f"expected_nulls={e_null} silver_nulls={a_null} "
                f"silver_rows_not_in_bronze={orphans}",
            )
            failed |= not ok

            cur.execute(RELEASE_SQL)
            bases = cur.fetchall()
            _report(
                "eia_release_basis",
                "recoverable",
                all(basis == "weekly_schedule" for basis, *_ in bases),
                "; ".join(
                    f"{basis} weeks={n} after_normal_thursday={late} "
                    f"before_normal_thursday={early} max_days_after_week={days}"
                    for basis, n, late, early, days in bases
                ),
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
        return run_checks(conn, include_silver=True)


if __name__ == "__main__":
    sys.exit(main())
