"""Quality checks for gold.weekly_natgas. Runs automatically inside
gold/jobs/weekly_natgas_build.py before it commits; can also be run on its own:

    uv run python quality/weekly_natgas_checks.py

Each check logs one line: QUALITY <check> <critical|recoverable> <PASS|WARN|FAIL> <counts>.
Critical checks that fail make the job exit 1; recoverable ones only log.

Checks:
    weekly_natgas_weeks         critical     one row per finished calendar week, 7 days apart
    weekly_natgas_public        critical     storage_week and cftc_report_date are exactly the
                                             newest ones released by the week's close in the
                                             silver tables (not later = no look-ahead, not
                                             earlier = the calendar is not stale)
    weekly_natgas_recomputed    critical     every column recomputed in Python from the silver
                                             tables (expected_rows below, a second, independent
                                             implementation of the SQL) equals the table
    weekly_natgas_coverage      recoverable  missing values from 2015-02 on, when every column
                                             should be filled
    weekly_natgas_no_new_report recoverable  weeks with no new storage or CFTC report
    weekly_natgas_extreme_moves recoverable  weeks where the Henry Hub log return is beyond
                                             +/-0.4, about +49% or -33% (kept; listed so analyses
                                             can test with and without them)
"""

from __future__ import annotations

import logging
import math
import os
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TABLE = "gold.weekly_natgas"
# "Same week in the 5 previous years": the weeks nearest the same calendar date.
YEARS_BACK_WEEKS = (52, 104, 157, 209, 261)
PRICE_LOOKBACK_DAYS = 6
FILLED_FROM = date(2015, 2, 1)  # five earlier years exist for every column from here
EXTREME_LOG_RETURN = 0.4
TOLERANCE = 1e-4
COLUMNS = (
    "week_ending",
    "week_start",
    "gas_season",
    "price_close_date",
    "hh_price",
    "hh_change",
    "hh_pct_change",
    "hh_log_return",
    "hh_week_high",
    "hh_week_low",
    "wti_price",
    "wti_change",
    "wti_pct_change",
    "wti_log_return",
    "storage_week",
    "storage_release_date",
    "storage_new_report",
    "storage_bcf",
    "storage_change_bcf",
    "storage_change_5yr_avg_bcf",
    "storage_surprise_bcf",
    "storage_5yr_avg_bcf",
    "storage_vs_5yr_avg_bcf",
    "storage_week_hdd",
    "storage_week_hdd_5yr_avg",
    "storage_week_hdd_anomaly",
    "storage_week_cdd",
    "storage_week_cdd_5yr_avg",
    "storage_week_cdd_anomaly",
    "weather_through",
    "hdd_7d",
    "hdd_7d_5yr_avg",
    "hdd_7d_anomaly",
    "cdd_7d",
    "cdd_7d_5yr_avg",
    "cdd_7d_anomaly",
    "cftc_report_date",
    "cftc_release_date",
    "cftc_new_report",
    "cftc_prev_report_date",
    "ng_open_interest",
    "ng_mm_long",
    "ng_mm_short",
    "ng_mm_net",
    "ng_mm_net_change",
    "ng_mm_net_pct_oi",
    "hh_log_return_cftc_window",
    "wti_open_interest",
    "wti_mm_net",
    "wti_mm_net_change",
    "wti_mm_net_pct_oi",
    "wti_log_return_cftc_window",
)

log = logging.getLogger("weekly_natgas_checks")

WEEKS_SQL = f"""
SELECT
    COUNT(*) AS weeks,
    MIN(week_ending) AS first_week,
    MAX(week_ending) AS last_week,
    (MAX(week_ending) - MIN(week_ending)) / 7 + 1 AS expected_weeks,
    (
        SELECT COUNT(*) FROM silver.calendar_weekly AS c
        WHERE c.price_close_date IS NOT NULL AND c.week_ending <= (
            SELECT MAX(price_date) FROM silver.eia_spot_price_daily
            WHERE commodity = 'natural_gas' AND price IS NOT NULL
        )
    ) AS finished_calendar_weeks
FROM {TABLE}
"""

PUBLIC_SQL = f"""
SELECT
    COUNT(*) FILTER (WHERE g.storage_week > s.newest) AS storage_ahead,
    COUNT(*) FILTER (WHERE g.cftc_report_date > f.newest) AS cftc_ahead,
    COUNT(*) FILTER (
        WHERE g.storage_week < s.newest OR (g.storage_week IS NULL AND s.newest IS NOT NULL)
    ) AS storage_stale,
    COUNT(*) FILTER (
        WHERE g.cftc_report_date < f.newest
        OR (g.cftc_report_date IS NULL AND f.newest IS NOT NULL)
    ) AS cftc_stale,
    COUNT(*) FILTER (WHERE g.weather_through > g.week_ending - 2) AS weather_ahead
FROM {TABLE} AS g
LEFT JOIN LATERAL (
    SELECT MAX(week_ending) AS newest FROM silver.eia_storage_weekly
    WHERE region = 'lower_48' AND release_date_est <= g.week_ending
) AS s ON TRUE
LEFT JOIN LATERAL (
    SELECT MAX(report_date) AS newest FROM silver.cftc_cot_weekly
    WHERE commodity = 'natural_gas' AND release_date_est < g.week_ending
) AS f ON TRUE
"""

COVERAGE_COLUMNS = (
    "hh_log_return",
    "wti_log_return",
    "storage_surprise_bcf",
    "storage_week_hdd_anomaly",
    "hdd_7d_anomaly",
    "ng_mm_net_change",
    "hh_log_return_cftc_window",
    "wti_mm_net_change",
)

COVERAGE_SQL = (
    "SELECT COUNT(*), "
    + ", ".join(f"COUNT(*) FILTER (WHERE {c} IS NULL)" for c in COVERAGE_COLUMNS)
    + f" FROM {TABLE} WHERE week_ending >= %s"
)

NO_NEW_REPORT_SQL = f"""
SELECT
    COUNT(*) FILTER (WHERE storage_new_report IS FALSE) AS no_new_storage,
    COUNT(*) FILTER (WHERE cftc_new_report IS FALSE) AS no_new_cftc
FROM {TABLE}
"""

EXTREME_SQL = f"""
SELECT COUNT(*), STRING_AGG(week_ending::TEXT, ', ' ORDER BY week_ending)
FROM {TABLE} WHERE ABS(hh_log_return) > %s
"""


# ---- second implementation of the table, in plain Python (no database access) ----------------


def five_year_avg(series: dict[date, object], day: date) -> Decimal | None:
    """Average of `series` on the same weekday 52, 104, 157, 209 and 261 weeks before `day`.
    None unless all five exist. Only earlier dates are read."""
    if day is None:
        return None
    values = [series.get(day - timedelta(weeks=w)) for w in YEARS_BACK_WEEKS]
    if any(v is None for v in values):
        return None
    return (sum(Decimal(v) for v in values) / 5).quantize(Decimal("0.1"))


def sum_7d(daily: dict[date, int], end: date) -> int | None:
    """Sum of the 7 days ending on `end`. None unless all 7 days have a value."""
    values = [daily.get(end - timedelta(days=i)) for i in range(7)]
    return None if any(v is None for v in values) else sum(values)


def last_price(prices: dict[date, Decimal], day: date | None) -> Decimal | None:
    """The price on `day`, or on the closest earlier day at most 6 days back."""
    if day is None:
        return None
    for back in range(PRICE_LOOKBACK_DAYS + 1):
        price = prices.get(day - timedelta(days=back))
        if price is not None:
            return price
    return None


def log_return(now, before) -> float | None:
    if now is None or before is None or now <= 0 or before <= 0:
        return None
    return math.log(now / before)


def _minus(a, b):
    return None if a is None or b is None else a - b


def expected_rows(
    calendar: list[dict],
    hh: dict[date, Decimal],
    wti: dict[date, Decimal],
    storage: dict[date, tuple[date, Decimal]],  # week_ending -> (release_date_est, bcf)
    hdd: dict[date, int],
    cdd: dict[date, int],
    cftc: dict[str, dict[date, tuple[date, int, int, int]]],
    # commodity -> report_date -> (release_date_est, open_interest, mm_long, mm_short)
) -> dict[date, dict]:
    """What gold.weekly_natgas should hold, worked out week by week from the silver values."""
    if not hh:
        return {}
    last_priced_day = max(hh)
    cal = {c["week_ending"]: c for c in calendar}
    level = {w: bcf for w, (_, bcf) in storage.items()}
    change = {w: _minus(level[w], level.get(w - timedelta(days=7))) for w in level}
    hdd_week = {d: sum_7d(hdd, d) for d in hdd}
    cdd_week = {d: sum_7d(cdd, d) for d in cdd}
    reports = {c: sorted(by_date) for c, by_date in cftc.items()}

    def week_prices(week: date) -> tuple[Decimal | None, Decimal | None]:
        row = cal.get(week)
        if row is None or row["price_close_date"] is None:
            return None, None
        return hh[row["price_close_date"]], last_price(wti, week)

    def positions(commodity: str, prices: dict, report: date | None) -> dict:
        by_date = cftc.get(commodity, {})
        if report is None or report not in by_date:
            return dict.fromkeys(
                ("release", "prev", "oi", "long", "short", "net", "net_change", "pct", "ret")
            )
        release, oi, long_, short = by_date[report]
        i = reports[commodity].index(report)
        prev = reports[commodity][i - 1] if i else None
        prev_net = by_date[prev][2] - by_date[prev][3] if prev else None
        net = long_ - short
        return {
            "release": release,
            "prev": prev,
            "oi": oi,
            "long": long_,
            "short": short,
            "net": net,
            "net_change": _minus(net, prev_net),
            "pct": 100 * net / oi if oi else None,
            "ret": log_return(last_price(prices, report), last_price(prices, prev)),
        }

    out = {}
    for week, c in cal.items():
        if c["price_close_date"] is None or week > last_priced_day:
            continue
        hh_now, wti_now = week_prices(week)
        hh_prev, wti_prev = week_prices(week - timedelta(days=7))
        wti_ok = wti_now is not None and wti_prev is not None and wti_now > 0 and wti_prev > 0
        sw, wt = c["known_storage_week"], c["known_weather_through"]
        s_release, s_level = storage.get(sw, (None, None))
        s_change = change.get(sw)
        s_avg_change, s_avg_level = five_year_avg(change, sw), five_year_avg(level, sw)
        ng = positions("natural_gas", hh, c["known_cftc_report"])
        oil = positions("wti_crude", wti, c["known_cftc_report"])
        sw_hdd, sw_cdd = hdd_week.get(sw), cdd_week.get(sw)
        sw_hdd_avg, sw_cdd_avg = five_year_avg(hdd_week, sw), five_year_avg(cdd_week, sw)
        kw_hdd, kw_cdd = hdd_week.get(wt), cdd_week.get(wt)
        kw_hdd_avg, kw_cdd_avg = five_year_avg(hdd_week, wt), five_year_avg(cdd_week, wt)
        since_last_close = week - timedelta(days=7)
        in_week = [hh[d] for i in range(7) if (d := week - timedelta(days=i)) in hh]
        out[week] = {
            "week_ending": week,
            "week_start": c["week_start"],
            "gas_season": c["gas_season"],
            "price_close_date": c["price_close_date"],
            "hh_price": hh_now,
            "hh_change": _minus(hh_now, hh_prev),
            "hh_pct_change": None if hh_prev is None else 100 * (hh_now / hh_prev - 1),
            "hh_log_return": log_return(hh_now, hh_prev),
            "hh_week_high": max(in_week),
            "hh_week_low": min(in_week),
            "wti_price": wti_now,
            "wti_change": wti_now - wti_prev if wti_ok else None,
            "wti_pct_change": 100 * (wti_now / wti_prev - 1) if wti_ok else None,
            "wti_log_return": log_return(wti_now, wti_prev),
            "storage_week": sw if sw in storage else None,
            "storage_release_date": s_release,
            "storage_new_report": None if s_release is None else s_release > since_last_close,
            "storage_bcf": s_level,
            "storage_change_bcf": s_change,
            "storage_change_5yr_avg_bcf": s_avg_change,
            "storage_surprise_bcf": _minus(s_change, s_avg_change),
            "storage_5yr_avg_bcf": s_avg_level,
            "storage_vs_5yr_avg_bcf": _minus(s_level, s_avg_level),
            "storage_week_hdd": sw_hdd,
            "storage_week_hdd_5yr_avg": sw_hdd_avg,
            "storage_week_hdd_anomaly": _minus(sw_hdd, sw_hdd_avg),
            "storage_week_cdd": sw_cdd,
            "storage_week_cdd_5yr_avg": sw_cdd_avg,
            "storage_week_cdd_anomaly": _minus(sw_cdd, sw_cdd_avg),
            "weather_through": wt,
            "hdd_7d": kw_hdd,
            "hdd_7d_5yr_avg": kw_hdd_avg,
            "hdd_7d_anomaly": _minus(kw_hdd, kw_hdd_avg),
            "cdd_7d": kw_cdd,
            "cdd_7d_5yr_avg": kw_cdd_avg,
            "cdd_7d_anomaly": _minus(kw_cdd, kw_cdd_avg),
            "cftc_report_date": c["known_cftc_report"] if ng["release"] else None,
            "cftc_release_date": ng["release"],
            "cftc_new_report": None if ng["release"] is None else ng["release"] >= since_last_close,
            "cftc_prev_report_date": ng["prev"],
            "ng_open_interest": ng["oi"],
            "ng_mm_long": ng["long"],
            "ng_mm_short": ng["short"],
            "ng_mm_net": ng["net"],
            "ng_mm_net_change": ng["net_change"],
            "ng_mm_net_pct_oi": ng["pct"],
            "hh_log_return_cftc_window": ng["ret"],
            "wti_open_interest": oil["oi"],
            "wti_mm_net": oil["net"],
            "wti_mm_net_change": oil["net_change"],
            "wti_mm_net_pct_oi": oil["pct"],
            "wti_log_return_cftc_window": oil["ret"],
        }
    return out


def same(expected, actual) -> bool:
    """Equal, allowing for the rounding the SQL applies to computed numbers."""
    if expected is None or actual is None:
        return expected is None and actual is None
    if isinstance(expected, (bool, date, str)) or isinstance(actual, (bool, date, str)):
        return expected == actual
    return abs(float(expected) - float(actual)) <= TOLERANCE


def compare(expected: dict[date, dict], actual: dict[date, dict]) -> list[tuple]:
    """(week_ending, column, expected, actual) for every difference, including missing weeks."""
    diffs = []
    for week in sorted(set(expected) | set(actual)):
        if week not in expected or week not in actual:
            diffs.append((week, "week_ending", week in expected, week in actual))
            continue
        for col in COLUMNS:
            if not same(expected[week][col], actual[week][col]):
                diffs.append((week, col, expected[week][col], actual[week][col]))
    return diffs


# ---- database side ---------------------------------------------------------------------------


def read_silver(conn) -> dict:
    """The silver values expected_rows needs, as plain dicts."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT week_ending, week_start, gas_season, price_close_date, known_storage_week, "
            "known_cftc_report, known_weather_through FROM silver.calendar_weekly"
        )
        names = [d.name for d in cur.description]
        calendar = [dict(zip(names, row, strict=True)) for row in cur]
        cur.execute(
            "SELECT commodity, price_date, price FROM silver.eia_spot_price_daily "
            "WHERE price IS NOT NULL"
        )
        prices: dict[str, dict] = {"natural_gas": {}, "wti_crude": {}}
        for commodity, day, price in cur:
            prices[commodity][day] = price
        cur.execute(
            "SELECT week_ending, release_date_est, working_gas_bcf "
            "FROM silver.eia_storage_weekly WHERE region = 'lower_48'"
        )
        storage = {w: (released, bcf) for w, released, bcf in cur}
        cur.execute(
            "SELECT obs_date, weighting, hdd, cdd FROM silver.noaa_degree_days_daily "
            "WHERE location = 'US'"
        )
        hdd, cdd = {}, {}
        for day, weighting, h, c in cur:
            if weighting == "gas" and h is not None:
                hdd[day] = h
            if weighting == "population" and c is not None:
                cdd[day] = c
        cur.execute(
            "SELECT commodity, report_date, release_date_est, open_interest, mm_long, mm_short "
            "FROM silver.cftc_cot_weekly"
        )
        cftc: dict[str, dict] = {}
        for commodity, report, released, oi, long_, short in cur:
            cftc.setdefault(commodity, {})[report] = (released, oi, long_, short)
    return {
        "calendar": calendar,
        "hh": prices["natural_gas"],
        "wti": prices["wti_crude"],
        "storage": storage,
        "hdd": hdd,
        "cdd": cdd,
        "cftc": cftc,
    }


def read_gold(conn) -> dict[date, dict]:
    with conn.cursor() as cur:
        cur.execute(f"SELECT {', '.join(COLUMNS)} FROM {TABLE}")
        return {row[0]: dict(zip(COLUMNS, row, strict=True)) for row in cur}


def _report(check: str, severity: str, ok: bool, detail: str) -> None:
    status = "PASS" if ok else ("FAIL" if severity == "critical" else "WARN")
    level = logging.INFO if ok else (logging.ERROR if severity == "critical" else logging.WARNING)
    log.log(level, "QUALITY %s %s %s %s", check, severity, status, detail)


def run_checks(conn) -> int:
    """Run the checks and log one line each. Returns 1 if a critical check failed, else 0."""
    failed = False
    with conn.cursor() as cur:
        cur.execute(WEEKS_SQL)
        weeks, first, last, expected, finished = cur.fetchone()
        ok = weeks > 0 and weeks == expected == finished
        _report(
            "weekly_natgas_weeks",
            "critical",
            ok,
            f"weeks={weeks} expected={expected} finished_calendar_weeks={finished} "
            f"first={first} last={last}",
        )
        failed |= not ok

        cur.execute(PUBLIC_SQL)
        s_ahead, c_ahead, s_stale, c_stale, w_ahead = cur.fetchone()
        ok = s_ahead == c_ahead == s_stale == c_stale == w_ahead == 0
        _report(
            "weekly_natgas_public",
            "critical",
            ok,
            f"storage_after_close={s_ahead} cftc_after_close={c_ahead} "
            f"weather_after_close={w_ahead} storage_older_than_public={s_stale} "
            f"cftc_older_than_public={c_stale}",
        )
        failed |= not ok

    actual = read_gold(conn)
    diffs = compare(expected_rows(**read_silver(conn)), actual)
    _report(
        "weekly_natgas_recomputed",
        "critical",
        not diffs,
        f"rows={len(actual)} columns={len(COLUMNS)} values_different={len(diffs)}"
        + (f" first={[str(x) for x in diffs[0]]}" if diffs else ""),
    )
    failed |= bool(diffs)

    with conn.cursor() as cur:
        cur.execute(COVERAGE_SQL, (FILLED_FROM,))
        rows, *nulls = cur.fetchone()
        missing = {c: n for c, n in zip(COVERAGE_COLUMNS, nulls, strict=True) if n}
        _report(
            "weekly_natgas_coverage",
            "recoverable",
            not missing,
            f"weeks_from_{FILLED_FROM}={rows} missing="
            + (", ".join(f"{c}:{n}" for c, n in missing.items()) or "0"),
        )

        cur.execute(NO_NEW_REPORT_SQL)
        no_storage, no_cftc = cur.fetchone()
        _report(
            "weekly_natgas_no_new_report",
            "recoverable",
            no_storage == 0 and no_cftc == 0,
            f"weeks_without_new_storage_report={no_storage} "
            f"weeks_without_new_cftc_report={no_cftc}",
        )

        cur.execute(EXTREME_SQL, (EXTREME_LOG_RETURN,))
        n, weeks_list = cur.fetchone()
        _report(
            "weekly_natgas_extreme_moves",
            "recoverable",
            n == 0,
            f"weeks_log_return_beyond_0.4={n}" + (f" [{weeks_list}]" if weeks_list else ""),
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
