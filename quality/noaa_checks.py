"""Quality checks for NOAA degree days. Runs automatically at the end of
bronze/jobs/noaa_ingest.py (bronze checks) and silver/jobs/noaa_clean.py (all checks);
can also be run on its own:

    uv run python quality/noaa_checks.py

Each check logs one line: QUALITY <check> <critical|recoverable> <PASS|WARN|FAIL> <counts>.
Critical checks that fail make the job exit 1; recoverable ones only log.

Checks (all on the latest loaded version of each bronze file):
    noaa_file_structure   critical     every file has Product/Regions/Weights + 'Region|' rows,
                                       and every data row has as many values as there are dates
    noaa_files_per_year   recoverable  5 files per year (StatesCONUS x2, Population x2, UtilityGas)
    noaa_sentinel_values  recoverable  in-scope values that are not a whole number 0..150
                                       (blank, M, -9999, 9999, ...): count logged, NULL in silver
    noaa_silver_rowcount  critical     silver holds exactly one value per in-scope region x day
                                       of every file, and its NULLs equal the sentinel count
    noaa_date_gaps        recoverable  days missing between the first and last date per series
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
FILES_PER_YEAR = 5
MAX_DEGREE_DAYS = 150

log = logging.getLogger("noaa_checks")

# One row per value of the latest version of each bronze file, with its region and whether the
# region is in scope for that file (states from StatesCONUS, CONUS from Population/UtilityGas).
VALUES_CTE = f"""
WITH latest AS (
    SELECT DISTINCT ON (source_file) source_file, file_sha256, loaded_at
    FROM bronze.noaa_degree_days_raw
    ORDER BY source_file, loaded_at DESC
),
lines AS (
    SELECT r.source_file, r.raw_line, SPLIT_PART(r.raw_line, '|', 1) AS region
    FROM bronze.noaa_degree_days_raw AS r
    JOIN latest AS l
        ON r.source_file = l.source_file
        AND r.file_sha256 = l.file_sha256
        AND r.loaded_at = l.loaded_at
),
vals AS (
    SELECT
        ln.source_file,
        ln.region,
        BTRIM(v.val) AS val,
        CASE
            WHEN ln.source_file LIKE '%StatesCONUS%' THEN ln.region IN ('PA', 'TX', 'NY', 'CA')
            ELSE ln.region = 'CONUS'
        END AS in_scope
    FROM lines AS ln
    CROSS JOIN LATERAL UNNEST(STRING_TO_ARRAY(ln.raw_line, '|')) WITH ORDINALITY AS v (val, ord)
    WHERE ln.raw_line LIKE '%|%' AND ln.region <> 'Region' AND v.ord > 1
),
flagged AS (
    SELECT
        *,
        CASE
            WHEN val ~ '^[0-9]{{1,3}}$' THEN val::INT > {MAX_DEGREE_DAYS}
            ELSE TRUE
        END AS bad
    FROM vals
)
"""

STRUCTURE_SQL = """
WITH latest AS (
    SELECT DISTINCT ON (source_file) source_file, file_sha256, loaded_at
    FROM bronze.noaa_degree_days_raw
    ORDER BY source_file, loaded_at DESC
),
lines AS (
    SELECT r.source_file, r.raw_line, ARRAY_LENGTH(STRING_TO_ARRAY(r.raw_line, '|'), 1) AS n
    FROM bronze.noaa_degree_days_raw AS r
    JOIN latest AS l
        ON r.source_file = l.source_file
        AND r.file_sha256 = l.file_sha256
        AND r.loaded_at = l.loaded_at
),
per_file AS (
    SELECT
        source_file,
        BOOL_OR(raw_line LIKE 'Product:%') AND BOOL_OR(raw_line LIKE 'Regions:%')
        AND BOOL_OR(raw_line LIKE 'Weights:%') AND BOOL_OR(raw_line LIKE 'Region|%') AS has_header,
        MAX(n) FILTER (WHERE raw_line LIKE 'Region|%') AS header_n,
        COUNT(*) FILTER (WHERE raw_line LIKE '%|%' AND raw_line NOT LIKE 'Region|%') AS data_rows,
        ARRAY_AGG(DISTINCT n) FILTER (
            WHERE raw_line LIKE '%|%' AND raw_line NOT LIKE 'Region|%'
        ) AS data_ns
    FROM lines
    GROUP BY source_file
)
SELECT
    COUNT(*) AS files,
    COUNT(*) FILTER (
        WHERE NOT has_header OR data_rows = 0 OR data_ns <> ARRAY[header_n]
    ) AS bad_files,
    STRING_AGG(source_file, ', ') FILTER (
        WHERE NOT has_header OR data_rows = 0 OR data_ns <> ARRAY[header_n]
    ) AS bad_list
FROM per_file
"""

FILES_PER_YEAR_SQL = f"""
WITH files AS (
    SELECT DISTINCT source_file, SPLIT_PART(source_file, '/', 1) AS yr
    FROM bronze.noaa_degree_days_raw
)
SELECT
    COUNT(DISTINCT yr) AS years,
    STRING_AGG(yr || ' (' || n || ')', ', ') FILTER (WHERE n <> {FILES_PER_YEAR}) AS short_years
FROM (SELECT yr, COUNT(*) AS n FROM files GROUP BY yr) AS t
"""

SENTINEL_SQL = (
    VALUES_CTE
    + """
SELECT
    COUNT(*) FILTER (WHERE in_scope) AS in_scope_values,
    COUNT(*) FILTER (WHERE in_scope AND bad) AS in_scope_bad,
    COUNT(*) FILTER (WHERE bad) AS all_regions_bad,
    STRING_AGG(DISTINCT val, ' ') FILTER (WHERE bad) AS bad_examples
FROM flagged
"""
)

SILVER_COUNT_SQL = (
    VALUES_CTE
    + """
, expected AS (
    SELECT
        COUNT(*) FILTER (WHERE in_scope) AS n_values,
        COUNT(*) FILTER (WHERE in_scope AND bad) AS n_bad
    FROM flagged
),
actual AS (
    SELECT
        COUNT(hdd_source_file) + COUNT(cdd_source_file) AS n_values,
        COUNT(*) FILTER (WHERE hdd IS NULL AND hdd_source_file IS NOT NULL)
        + COUNT(*) FILTER (WHERE cdd IS NULL AND cdd_source_file IS NOT NULL) AS n_null
    FROM silver.noaa_degree_days_daily
)
SELECT e.n_values, a.n_values, e.n_bad, a.n_null
FROM expected AS e CROSS JOIN actual AS a
"""
)

DATE_GAPS_SQL = """
SELECT location, weighting, measure, first_day, last_day,
    (last_day - first_day + 1) - days AS missing_days
FROM (
    SELECT location, weighting, 'hdd' AS measure, MIN(obs_date) AS first_day,
        MAX(obs_date) AS last_day, COUNT(*) AS days
    FROM silver.noaa_degree_days_daily WHERE hdd_source_file IS NOT NULL
    GROUP BY location, weighting
    UNION ALL
    SELECT location, weighting, 'cdd', MIN(obs_date), MAX(obs_date), COUNT(*)
    FROM silver.noaa_degree_days_daily WHERE cdd_source_file IS NOT NULL
    GROUP BY location, weighting
) AS s
ORDER BY weighting, location, measure
"""


def _report(check: str, severity: str, ok: bool, detail: str) -> None:
    status = "PASS" if ok else ("FAIL" if severity == "critical" else "WARN")
    level = logging.INFO if ok else (logging.ERROR if severity == "critical" else logging.WARNING)
    log.log(level, "QUALITY %s %s %s %s", check, severity, status, detail)


def run_checks(conn, include_silver: bool = True) -> int:
    """Run the checks and log one line each. Returns 1 if a critical check failed, else 0."""
    failed = False
    with conn.cursor() as cur:
        cur.execute(STRUCTURE_SQL)
        files, bad_files, bad_list = cur.fetchone()
        _report(
            "noaa_file_structure",
            "critical",
            bad_files == 0 and files > 0,
            f"files={files} bad_files={bad_files}" + (f" [{bad_list}]" if bad_list else ""),
        )
        failed |= bad_files != 0 or files == 0

        cur.execute(FILES_PER_YEAR_SQL)
        years, short_years = cur.fetchone()
        _report(
            "noaa_files_per_year",
            "recoverable",
            short_years is None,
            f"years={years}"
            + (f" years_not_{FILES_PER_YEAR}_files=[{short_years}]" if short_years else ""),
        )

        cur.execute(SENTINEL_SQL)
        n_values, n_bad, n_bad_all, examples = cur.fetchone()
        _report(
            "noaa_sentinel_values",
            "recoverable",
            n_bad == 0,
            f"in_scope_values={n_values} missing_or_sentinel={n_bad} "
            f"(all regions: {n_bad_all})" + (f" examples=[{examples[:80]}]" if examples else ""),
        )

        if include_silver:
            cur.execute(SILVER_COUNT_SQL)
            expected, actual, expected_null, actual_null = cur.fetchone()
            ok = expected == actual and expected_null == actual_null
            _report(
                "noaa_silver_rowcount",
                "critical",
                ok,
                f"expected_values={expected} silver_values={actual} "
                f"expected_nulls={expected_null} silver_nulls={actual_null}",
            )
            failed |= not ok

            cur.execute(DATE_GAPS_SQL)
            series = cur.fetchall()
            gaps = [s for s in series if s[5] != 0]
            _report(
                "noaa_date_gaps",
                "recoverable",
                not gaps,
                f"series={len(series)} "
                + "; ".join(f"{loc}/{w}/{m} {a}..{b} missing={n}" for loc, w, m, a, b, n in series),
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
