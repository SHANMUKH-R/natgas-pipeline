"""Quality checks for the shared weekly calendar. Runs automatically at the end of
silver/jobs/calendar_build.py; can also be run on its own:

    uv run python quality/calendar_checks.py

Each check logs one line: QUALITY <check> <critical|recoverable> <PASS|WARN|FAIL> <counts>.
Critical checks that fail make the job exit 1; recoverable ones only log.

Checks:
    calendar_contiguous    critical     one row per Friday from 2010-01-01, 7 days apart, no gaps
    calendar_no_lookahead  critical     every known_storage_week was released on or before the
                                        week's close and every known_cftc_report before it,
                                        re-checked against the source tables
    calendar_matches_source critical    release dates in the calendar equal the source tables
    calendar_coverage      recoverable  weeks with no storage week / CFTC report / price day
    calendar_known_lag     recoverable  how far back the known storage week and CFTC report are
                                        (normally 7 and 10 days); other lags are counted
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

log = logging.getLogger("calendar_checks")

CONTIGUOUS_SQL = """
SELECT
    COUNT(*) AS weeks,
    MIN(week_ending) AS first_week,
    MAX(week_ending) AS last_week,
    (MAX(week_ending) - MIN(week_ending)) / 7 + 1 AS expected_weeks
FROM silver.calendar_weekly
"""

LOOKAHEAD_SQL = """
SELECT
    COUNT(*) FILTER (WHERE s.release_date_est > c.week_ending) AS storage_lookahead,
    COUNT(*) FILTER (WHERE f.release_date_est >= c.week_ending) AS cftc_lookahead,
    COUNT(*) FILTER (WHERE c.known_storage_week IS NOT NULL AND s.week_ending IS NULL)
    + COUNT(*) FILTER (WHERE c.known_cftc_report IS NOT NULL AND f.report_date IS NULL)
    AS dangling
FROM silver.calendar_weekly AS c
LEFT JOIN silver.eia_storage_weekly AS s
    ON c.known_storage_week = s.week_ending AND s.region = 'lower_48'
LEFT JOIN silver.cftc_cot_weekly AS f
    ON c.known_cftc_report = f.report_date AND f.contract_code = '023651'
"""

MATCHES_SQL = """
SELECT
    COUNT(*) FILTER (
        WHERE s.week_ending IS NOT NULL
        AND c.storage_release_date IS DISTINCT FROM s.release_date_est
    ) AS storage_mismatch,
    COUNT(*) FILTER (
        WHERE c.cftc_report_date IS NOT NULL
        AND c.cftc_release_date IS DISTINCT FROM f.release_date_est
    ) AS cftc_mismatch
FROM silver.calendar_weekly AS c
LEFT JOIN silver.eia_storage_weekly AS s
    ON c.week_ending = s.week_ending AND s.region = 'lower_48'
LEFT JOIN silver.cftc_cot_weekly AS f
    ON c.cftc_report_date = f.report_date AND f.contract_code = '023651'
"""

COVERAGE_SQL = """
SELECT
    COUNT(*) FILTER (WHERE storage_release_date IS NULL) AS no_storage,
    COUNT(*) FILTER (WHERE cftc_report_date IS NULL) AS no_cftc,
    COUNT(*) FILTER (WHERE price_close_date IS NULL) AS no_price,
    STRING_AGG(week_ending::TEXT, ', ' ORDER BY week_ending) FILTER (
        WHERE price_close_date IS NULL
    ) AS no_price_weeks
FROM silver.calendar_weekly
"""

LAG_SQL = """
SELECT 'storage' AS src, week_ending - known_storage_week AS lag_days, COUNT(*) AS weeks
FROM silver.calendar_weekly WHERE known_storage_week IS NOT NULL GROUP BY 2
UNION ALL
SELECT 'cftc' AS src, week_ending - known_cftc_report AS lag_days, COUNT(*) AS weeks
FROM silver.calendar_weekly WHERE known_cftc_report IS NOT NULL GROUP BY 2
ORDER BY 1, 2
"""


def _report(check: str, severity: str, ok: bool, detail: str) -> None:
    status = "PASS" if ok else ("FAIL" if severity == "critical" else "WARN")
    level = logging.INFO if ok else (logging.ERROR if severity == "critical" else logging.WARNING)
    log.log(level, "QUALITY %s %s %s %s", check, severity, status, detail)


def run_checks(conn) -> int:
    """Run the checks and log one line each. Returns 1 if a critical check failed, else 0."""
    failed = False
    with conn.cursor() as cur:
        cur.execute(CONTIGUOUS_SQL)
        weeks, first, last, expected = cur.fetchone()
        ok = weeks > 0 and weeks == expected and str(first) == "2010-01-01"
        _report(
            "calendar_contiguous",
            "critical",
            ok,
            f"weeks={weeks} expected={expected} first={first} last={last}",
        )
        failed |= not ok

        cur.execute(LOOKAHEAD_SQL)
        s_ahead, c_ahead, dangling = cur.fetchone()
        ok = s_ahead == 0 and c_ahead == 0 and dangling == 0
        _report(
            "calendar_no_lookahead",
            "critical",
            ok,
            f"storage_released_after_close={s_ahead} cftc_released_after_close={c_ahead} "
            f"known_pointers_without_source_row={dangling}",
        )
        failed |= not ok

        cur.execute(MATCHES_SQL)
        s_bad, c_bad = cur.fetchone()
        ok = s_bad == 0 and c_bad == 0
        _report(
            "calendar_matches_source",
            "critical",
            ok,
            f"storage_release_mismatch={s_bad} cftc_release_mismatch={c_bad}",
        )
        failed |= not ok

        cur.execute(COVERAGE_SQL)
        no_storage, no_cftc, no_price, no_price_weeks = cur.fetchone()
        _report(
            "calendar_coverage",
            "recoverable",
            no_storage == 0 and no_cftc == 0 and no_price == 0,
            f"weeks_without_storage={no_storage} weeks_without_cftc={no_cftc} "
            f"weeks_without_price_day={no_price}"
            + (f" [{no_price_weeks[:120]}]" if no_price_weeks else ""),
        )

        cur.execute(LAG_SQL)
        lags = cur.fetchall()
        unusual = [(s, d, n) for s, d, n in lags if d != {"storage": 7, "cftc": 10}[s]]
        _report(
            "calendar_known_lag",
            "recoverable",
            not unusual,
            "; ".join(f"{s} {d}d={n}" for s, d, n in lags),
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
