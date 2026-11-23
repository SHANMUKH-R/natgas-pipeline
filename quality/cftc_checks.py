"""Quality checks for CFTC trader positions. Runs automatically at the end of
bronze/jobs/cftc_ingest.py (bronze checks) and silver/jobs/cftc_clean.py (all checks);
can also be run on its own:

    uv run python quality/cftc_checks.py

Each check logs one line: QUALITY <check> <critical|recoverable> <PASS|WARN|FAIL> <counts>.
Critical checks that fail make the job exit 1; recoverable ones only log.

Checks (all on the latest loaded version of each bronze record):
    cftc_bronze_keys        critical     every record has an id, a contract code we load and
                                         a report date; no two share a contract + report date
    cftc_positions_numeric  critical     the 14 position fields are present and whole numbers
    cftc_absent_fields      recoverable  fields the API left out of a record (NULL in bronze)
    cftc_untrimmed_text     recoverable  values with stray spaces around them
    cftc_label_changes      recoverable  market names / contract-unit texts used per contract
    cftc_report_weekday     recoverable  report dates that are not a Tuesday (holiday weeks)
    cftc_week_gaps          recoverable  reports not 7 days apart; more than 8 = a missing week
    cftc_position_identity  recoverable  long and short sides must each add up to open interest
    cftc_crop_year_split    recoverable  rows where an _old column differs from its _all twin
                                         (0 = safe to leave the crop-year columns out of silver)
    cftc_silver_rowcount    critical     silver has exactly one row per bronze record, and its
                                         NULLs equal the fields bronze is missing
    cftc_release_basis      recoverable  how each release date was set: the normal Friday rule,
                                         or a date CFTC rescheduled the report to (late weeks)
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CONTRACT_CODES = ("023651", "067651")
POSITION_FIELDS = (
    "open_interest_all",
    "prod_merc_positions_long",
    "prod_merc_positions_short",
    "swap_positions_long_all",
    "swap__positions_short_all",
    "swap__positions_spread_all",
    "m_money_positions_long_all",
    "m_money_positions_short_all",
    "m_money_positions_spread",
    "other_rept_positions_long",
    "other_rept_positions_short",
    "other_rept_positions_spread",
    "nonrept_positions_long_all",
    "nonrept_positions_short_all",
)
# bronze fields that become nullable silver columns
OPTIONAL_FIELDS = (
    "change_in_open_interest_all",
    "change_in_m_money_long_all",
    "change_in_m_money_short_all",
    "traders_tot_all",
    "traders_m_money_long_all",
    "traders_m_money_short_all",
)
LINEAGE = ("source_url", "record_sha256", "loaded_at")

log = logging.getLogger("cftc_checks")

# Latest loaded version of each bronze record.
LATEST_CTE = """
WITH latest AS (
    SELECT DISTINCT ON (id) *
    FROM bronze.cftc_cot_raw
    ORDER BY id ASC, loaded_at DESC
)
"""

_codes = ", ".join(f"'{c}'" for c in CONTRACT_CODES)
_lineage = ", ".join(f"'{c}'" for c in LINEAGE)

KEYS_SQL = (
    LATEST_CTE
    + f"""
SELECT
    (SELECT COUNT(*) FROM latest) AS n_records,
    (SELECT COUNT(*) FROM latest WHERE id IS NULL OR BTRIM(id) = '') AS no_id,
    (
        SELECT COUNT(*) FROM latest
        WHERE cftc_contract_market_code IS NULL
            OR BTRIM(cftc_contract_market_code) NOT IN ({_codes})
    ) AS bad_code,
    (
        SELECT COUNT(*) FROM latest
        WHERE report_date_as_yyyy_mm_dd IS NULL
            OR report_date_as_yyyy_mm_dd !~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}'
    ) AS bad_date,
    (
        SELECT COUNT(*) FROM (
            SELECT 1 AS one
            FROM latest
            GROUP BY BTRIM(cftc_contract_market_code), report_date_as_yyyy_mm_dd
            HAVING COUNT(*) > 1
        ) AS d
    ) AS dup_keys
"""
)

NUMERIC_SQL = (
    LATEST_CTE
    + """
SELECT
    COUNT(*) AS n_values,
    COUNT(*) FILTER (WHERE v.val IS NULL OR BTRIM(v.val) !~ '^-?[0-9]+$') AS n_bad
FROM latest AS l
CROSS JOIN LATERAL (VALUES {values}) AS v (val)
""".format(values=", ".join(f"(l.{f})" for f in POSITION_FIELDS))
)

ABSENT_SQL = (
    LATEST_CTE
    + f"""
SELECT
    COUNT(*) AS absent_cells,
    COUNT(DISTINCT l.id) AS records_affected,
    COUNT(DISTINCT e.key) AS fields_affected,
    STRING_AGG(DISTINCT l.id, ' ') AS record_ids
FROM latest AS l
CROSS JOIN LATERAL JSONB_EACH(TO_JSONB(l)) AS e
WHERE e.value = 'null'::JSONB AND e.key NOT IN ({_lineage})
"""
)

UNTRIMMED_SQL = (
    LATEST_CTE
    + f"""
SELECT
    COUNT(*) AS untrimmed_values,
    STRING_AGG(DISTINCT e.key, ' ') AS fields
FROM latest AS l
CROSS JOIN LATERAL JSONB_EACH_TEXT(TO_JSONB(l)) AS e
WHERE e.value <> BTRIM(e.value) AND e.key NOT IN ({_lineage})
"""
)

LABELS_SQL = (
    LATEST_CTE
    + """
SELECT
    BTRIM(cftc_contract_market_code) AS code,
    COUNT(DISTINCT market_and_exchange_names) AS n_names,
    COUNT(DISTINCT contract_units) AS n_units,
    MIN(LEFT(report_date_as_yyyy_mm_dd, 10)) FILTER (
        WHERE market_and_exchange_names LIKE 'NAT GAS NYME%'
        OR market_and_exchange_names LIKE 'WTI-PHYSICAL%'
    ) AS new_name_from
FROM latest
GROUP BY BTRIM(cftc_contract_market_code)
ORDER BY code
"""
)

DATES_CTE = (
    LATEST_CTE
    + """
, dated AS (
    SELECT
        BTRIM(cftc_contract_market_code) AS code,
        LEFT(report_date_as_yyyy_mm_dd, 10)::DATE AS report_date
    FROM latest
),
stepped AS (
    SELECT
        code,
        report_date,
        report_date - LAG(report_date) OVER (PARTITION BY code ORDER BY report_date) AS step
    FROM dated
)
"""
)

WEEKDAY_SQL = (
    DATES_CTE
    + """
SELECT
    COUNT(*) FILTER (WHERE EXTRACT(ISODOW FROM report_date) <> 2) AS not_tuesday,
    COUNT(*) AS n_reports
FROM dated
"""
)

GAPS_SQL = (
    DATES_CTE
    + """
SELECT
    COUNT(*) FILTER (WHERE step <> 7) AS not_7_days,
    COUNT(*) FILTER (WHERE step > 8) AS missing_weeks,
    MIN(report_date)::TEXT AS first_report,
    MAX(report_date)::TEXT AS last_report
FROM stepped
"""
)

IDENTITY_SQL = (
    LATEST_CTE
    + """
SELECT
    COUNT(*) FILTER (
        WHERE prod_merc_positions_long::BIGINT + swap_positions_long_all::BIGINT
        + swap__positions_spread_all::BIGINT + m_money_positions_long_all::BIGINT
        + m_money_positions_spread::BIGINT + other_rept_positions_long::BIGINT
        + other_rept_positions_spread::BIGINT + nonrept_positions_long_all::BIGINT
        <> open_interest_all::BIGINT
    ) AS long_side_bad,
    COUNT(*) FILTER (
        WHERE prod_merc_positions_short::BIGINT + swap__positions_short_all::BIGINT
        + swap__positions_spread_all::BIGINT + m_money_positions_short_all::BIGINT
        + m_money_positions_spread::BIGINT + other_rept_positions_short::BIGINT
        + other_rept_positions_spread::BIGINT + nonrept_positions_short_all::BIGINT
        <> open_interest_all::BIGINT
    ) AS short_side_bad,
    COUNT(*) AS n_records
FROM latest
"""
)

CROP_YEAR_SQL = (
    LATEST_CTE
    + """
SELECT
    COUNT(DISTINCT e.key) AS pairs,
    COUNT(DISTINCT l.id) FILTER (
        WHERE e.value IS DISTINCT FROM (TO_JSONB(l) ->> (LEFT(e.key, -4) || '_all'))
    ) AS rows_with_split,
    COUNT(DISTINCT l.id) FILTER (WHERE COALESCE(l.open_interest_other, '0') <> '0') AS other_oi,
    COUNT(DISTINCT l.id) AS n_records
FROM latest AS l
CROSS JOIN LATERAL JSONB_EACH_TEXT(TO_JSONB(l)) AS e
WHERE RIGHT(e.key, 4) = '_old' AND JSONB_EXISTS(TO_JSONB(l), LEFT(e.key, -4) || '_all')
"""
)

SILVER_SQL = (
    LATEST_CTE
    + """
, expected AS (
    SELECT
        COUNT(*) AS n_rows,
        {expected_nulls} AS n_null
    FROM latest
),
actual AS (
    SELECT
        COUNT(*) AS n_rows,
        {actual_nulls} AS n_null,
        COUNT(*) FILTER (WHERE mm_net <> mm_long - mm_short) AS bad_net
    FROM silver.cftc_cot_weekly
),
orphans AS (
    SELECT COUNT(*) AS n
    FROM silver.cftc_cot_weekly AS s
    WHERE NOT EXISTS (SELECT 1 FROM latest AS l WHERE BTRIM(l.id) = s.bronze_id)
)
SELECT e.n_rows, a.n_rows, e.n_null, a.n_null, o.n, a.bad_net
FROM expected AS e CROSS JOIN actual AS a CROSS JOIN orphans AS o
""".format(
        expected_nulls=" + ".join(f"COUNT(*) FILTER (WHERE {f} IS NULL)" for f in OPTIONAL_FIELDS),
        actual_nulls=" + ".join(
            f"COUNT(*) FILTER (WHERE {c} IS NULL)"
            for c in (
                "chg_open_interest",
                "chg_mm_long",
                "chg_mm_short",
                "traders_total",
                "traders_mm_long",
                "traders_mm_short",
            )
        ),
    )
)


RELEASE_SQL = """
SELECT
    release_date_basis,
    COUNT(*) AS n_rows,
    COUNT(DISTINCT report_date) AS n_reports,
    MAX(release_date_est - report_date) AS max_days_after
FROM silver.cftc_cot_weekly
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
        n_records, no_id, bad_code, bad_date, dup_keys = cur.fetchone()
        ok = n_records > 0 and no_id == bad_code == bad_date == dup_keys == 0
        _report(
            "cftc_bronze_keys",
            "critical",
            ok,
            f"records={n_records} no_id={no_id} bad_code={bad_code} bad_date={bad_date} "
            f"duplicate_contract_dates={dup_keys}",
        )
        failed |= not ok
        if not ok:
            return 1  # the remaining checks cast these fields and would only raise

        cur.execute(NUMERIC_SQL)
        n_values, n_bad = cur.fetchone()
        _report(
            "cftc_positions_numeric",
            "critical",
            n_bad == 0,
            f"position_values={n_values} missing_or_not_whole_number={n_bad}",
        )
        failed |= n_bad != 0

        cur.execute(ABSENT_SQL)
        absent, recs, fields, rec_ids = cur.fetchone()
        _report(
            "cftc_absent_fields",
            "recoverable",
            absent == 0,
            f"absent_cells={absent} records={recs} fields={fields}"
            + (f" ids=[{rec_ids[:80]}]" if rec_ids else ""),
        )

        cur.execute(UNTRIMMED_SQL)
        untrimmed, fields = cur.fetchone()
        _report(
            "cftc_untrimmed_text",
            "recoverable",
            untrimmed == 0,
            f"untrimmed_values={untrimmed}" + (f" fields=[{fields}]" if fields else ""),
        )

        cur.execute(LABELS_SQL)
        labels = cur.fetchall()
        _report(
            "cftc_label_changes",
            "recoverable",
            all(names == 1 and units == 1 for _, names, units, _ in labels),
            "; ".join(
                f"{code} market_names={names} unit_texts={units} new_name_from={since}"
                for code, names, units, since in labels
            ),
        )

        cur.execute(WEEKDAY_SQL)
        not_tuesday, n_reports = cur.fetchone()
        _report(
            "cftc_report_weekday",
            "recoverable",
            not_tuesday == 0,
            f"reports={n_reports} not_tuesday={not_tuesday}",
        )

        cur.execute(GAPS_SQL)
        not_7, missing_weeks, first, last = cur.fetchone()
        _report(
            "cftc_week_gaps",
            "recoverable",
            not_7 == 0,
            f"{first}..{last} steps_not_7_days={not_7} missing_weeks={missing_weeks}",
        )

        if n_bad == 0:  # the sums below cast the position fields
            cur.execute(IDENTITY_SQL)
            long_bad, short_bad, n = cur.fetchone()
            _report(
                "cftc_position_identity",
                "recoverable",
                long_bad == 0 and short_bad == 0,
                f"records={n} long_side_off={long_bad} short_side_off={short_bad}",
            )

        cur.execute(CROP_YEAR_SQL)
        pairs, split_rows, other_oi, n = cur.fetchone()
        _report(
            "cftc_crop_year_split",
            "recoverable",
            split_rows == 0 and other_oi == 0,
            f"records={n} old_all_pairs={pairs} rows_where_old_differs_from_all={split_rows} "
            f"rows_with_other_open_interest={other_oi}",
        )

        if include_silver:
            cur.execute(SILVER_SQL)
            expected, actual, expected_null, actual_null, orphans, bad_net = cur.fetchone()
            ok = (
                expected == actual
                and expected_null == actual_null
                and orphans == 0
                and bad_net == 0
            )
            _report(
                "cftc_silver_rowcount",
                "critical",
                ok,
                f"bronze_records={expected} silver_rows={actual} expected_nulls={expected_null} "
                f"silver_nulls={actual_null} silver_rows_not_in_bronze={orphans}",
            )
            failed |= not ok

            cur.execute(RELEASE_SQL)
            bases = cur.fetchall()
            _report(
                "cftc_release_basis",
                "recoverable",
                all(basis == "weekly_schedule" for basis, *_ in bases),
                "; ".join(
                    f"{basis} rows={n} reports={reports} max_days_after_report={days}"
                    for basis, n, reports, days in bases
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
