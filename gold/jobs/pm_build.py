"""Prediction-market silver -> gold.pm_forecast and gold.pm_implied_price (Question 4).

Both tables are rebuilt in SQL inside the database, in one transaction:
    pm_forecast       every resolved market's probability 1, 3, 7 and 14 days before it
                      closed, next to the result and its Brier score (how accurate were the odds?)
    pm_implied_price  per Kalshi monthly event per day, the month-end gas price implied by the
                      "close above $X" strike ladder, next to the front-month futures close
                      (silver.stooq_ng_futures_daily), the price Kalshi settles on
The SQL lives next to this file: pm_build_forecast.sql and pm_build_implied_price.sql.

Usage:
    make run JOB=gold/jobs/pm_build.py
    uv run python gold/jobs/pm_build.py --schema scratch_rohan    # test in a scratch schema
    # read silver tables from a scratch schema too (new silver not loaded yet):
    uv run python gold/jobs/pm_build.py --schema scratch_rohan --silver-schema scratch_rohan

Critical (job stops, the transaction is rolled back, gold is not changed):
    - either table comes out empty
    - a resolved market with a usable price (not an empty-book midpoint) before the day it
      actually closed gets no 1-day forecast row
Recoverable (counted and logged, rows still written):
    - resolved markets with no daily prices (no forecast rows; see PM-4)
    - resolved markets with no usable price before the day they actually closed (no rows)
    - forecasts taken from a price more than 2 days before the horizon (days_stale > 2)
    - forecasts taken from a market's first price (Polymarket 0.50 placeholders)
    - Kalshi days whose ladder does not cross 0.50 exactly once (implied_median NULL)
    - markets that closed before their scheduled end (horizons count back from the real close)
    - days on which futures_close is already the settling contract (design note, FUT-7)
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
JOBS_DIR = Path(__file__).resolve().parent
TABLES = ("pm_forecast", "pm_implied_price")
log = logging.getLogger("pm_build")


class CriticalError(Exception):
    """A problem that must stop the job before gold changes."""


def for_schema(sql: str, schema: str, silver_schema: str = "silver") -> str:
    """Point gold SQL at another target schema and, for test runs, another silver schema."""
    return sql.replace("gold.", f"{schema}.").replace("silver.", f"{silver_schema}.")


def report(name: str, severity: str, ok: bool, detail: str) -> None:
    level = logging.INFO if ok else (logging.ERROR if severity == "critical" else logging.WARNING)
    log.log(
        level,
        "QUALITY %s %s %s %s",
        name,
        severity,
        "PASS" if ok else ("FAIL" if severity == "critical" else "WARN"),
        detail,
    )


def build(conn, schema: str, silver_schema: str = "silver") -> dict[str, int]:
    """Rebuild both tables in one transaction; raise CriticalError (rolled back) on a bad build."""
    counts = {}
    with conn.cursor() as cur:

        def run(sql: str) -> None:
            cur.execute(for_schema(sql, schema, silver_schema))

        if schema.startswith("scratch_"):
            run(f"CREATE SCHEMA IF NOT EXISTS {schema}")
        for table in TABLES:
            ddl = (REPO_ROOT / "gold" / "tables" / f"{table}.sql").read_text()
            run(ddl)
            run(f"DELETE FROM {schema}.{table}")
            sql = (JOBS_DIR / f"pm_build_{table[3:]}.sql").read_text()
            run(sql)
            counts[table] = cur.rowcount
            if counts[table] <= 0:
                raise CriticalError(f"{schema}.{table} came out empty")

        run(
            f"""
            SELECT COUNT(*) FROM silver.pm_market AS m
            WHERE m.resolved_yes IS NOT NULL
              AND EXISTS (SELECT 1 FROM silver.pm_price AS p
                          WHERE p.platform = m.platform AND p.market_id = m.market_id
                            AND (p.bid_ask_spread IS NULL OR p.bid_ask_spread <= 0.5)
                            AND p.price_date <= LEAST(
                                (m.period_end AT TIME ZONE 'America/New_York')::DATE,
                                (m.closed_time AT TIME ZONE 'America/New_York')::DATE
                            ) - 1)
              AND NOT EXISTS (SELECT 1 FROM {schema}.pm_forecast AS f
                              WHERE f.platform = m.platform AND f.market_id = m.market_id
                                AND f.horizon_days = 1)
            """
        )
        missing = cur.fetchone()[0]
        report(
            "pm_gold_forecast_coverage", "critical", missing == 0, f"priced_but_missing={missing}"
        )
        if missing:
            raise CriticalError(f"{missing} markets priced before close have no 1-day forecast")
    return counts


def recoverable(conn, schema: str, silver_schema: str = "silver") -> None:
    with conn.cursor() as cur:

        def run(sql: str) -> None:
            cur.execute(for_schema(sql, schema, silver_schema))

        run(
            """
            SELECT COUNT(*) FROM silver.pm_market AS m
            WHERE m.resolved_yes IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM silver.pm_price AS p
                              WHERE p.platform = m.platform AND p.market_id = m.market_id)
            """
        )
        n = cur.fetchone()[0]
        report("pm_gold_unpriced_markets", "recoverable", n == 0, f"resolved_without_prices={n}")
        run(
            """
            SELECT COUNT(DISTINCT (m.platform, m.market_id)) FROM silver.pm_market AS m
            WHERE m.resolved_yes IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM silver.pm_price AS p
                              WHERE p.platform = m.platform AND p.market_id = m.market_id
                                AND (p.bid_ask_spread IS NULL OR p.bid_ask_spread <= 0.5)
                                AND p.price_date <= LEAST(
                                    (m.period_end AT TIME ZONE 'America/New_York')::DATE,
                                    (m.closed_time AT TIME ZONE 'America/New_York')::DATE
                                ) - 1)
              AND EXISTS (SELECT 1 FROM silver.pm_price AS p
                          WHERE p.platform = m.platform AND p.market_id = m.market_id)
            """
        )
        n = cur.fetchone()[0]
        report(
            "pm_gold_priced_only_at_close",
            "recoverable",
            n == 0,
            f"markets with no usable price before their last day={n}",
        )
        run(
            f"SELECT COUNT(*) FILTER (WHERE days_stale > 2), COUNT(*) FILTER (WHERE first_point), "
            f"COUNT(*) FROM {schema}.pm_forecast"
        )
        stale, first, total = cur.fetchone()
        report("pm_gold_stale_forecasts", "recoverable", stale == 0, f"{stale} of {total} rows")
        report("pm_gold_first_point", "recoverable", first == 0, f"{first} of {total} rows")
        run(
            f"SELECT COUNT(*) FILTER (WHERE implied_median IS NULL), COUNT(*) "
            f"FROM {schema}.pm_implied_price"
        )
        no_median, days = cur.fetchone()
        report("pm_gold_no_median", "recoverable", no_median == 0, f"{no_median} of {days} days")
        run(
            f"SELECT COUNT(DISTINCT market_id) FILTER (WHERE closed_early), "
            f"COUNT(DISTINCT market_id) FROM {schema}.pm_forecast"
        )
        early, markets = cur.fetchone()
        report(
            "pm_gold_closed_early",
            "recoverable",
            early == 0,
            f"{early} of {markets} markets closed before their scheduled end; horizons count "
            "back from the actual close",
        )
        run(
            f"SELECT COUNT(*) FILTER (WHERE settling_contract), "
            f"COUNT(*) FILTER (WHERE settling_contract AND implied_median IS NOT NULL), "
            f"COUNT(*) FILTER (WHERE roll_window) FROM {schema}.pm_implied_price"
        )
        settling, settling_median, roll = cur.fetchone()
        report(
            "pm_gold_settling_contract_days",
            "recoverable",
            True,
            f"design note: futures_close is the settling contract on {settling} days "
            f"({settling_median} with a median); {roll} days in a roll window (FUT-7)",
        )
        run(
            f"SELECT n_crossings, COUNT(*) FROM {schema}.pm_implied_price "
            f"GROUP BY n_crossings ORDER BY n_crossings"
        )
        by_n = dict(cur.fetchall())
        not_one = sum(n for k, n in by_n.items() if k != 1)
        report(
            "pm_gold_ladder_crossings",
            "recoverable",
            not_one == 0,
            f"{not_one} of {sum(by_n.values())} days do not cross 0.50 exactly once "
            f"(days by crossings: {by_n}); implied_median left NULL on those days",
        )
        run(
            f"SELECT COUNT(*) FILTER (WHERE futures_close IS NULL), COUNT(*) "
            f"FROM {schema}.pm_implied_price"
        )
        no_fut, days = cur.fetchone()
        report("pm_gold_no_futures", "recoverable", no_fut == 0, f"{no_fut} of {days} days")


def connect_pg():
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--schema", default="gold", help="target schema (scratch_<name> to test)")
    parser.add_argument(
        "--silver-schema", default="silver", help="schema to read silver tables from"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.schema != "gold" and not args.schema.startswith("scratch_"):
        log.error("CRITICAL --schema must be gold or scratch_<name> -- job stopped")
        return 1
    with connect_pg() as conn:
        try:
            counts = build(conn, args.schema, args.silver_schema)
        except CriticalError as exc:
            conn.rollback()
            log.error("CRITICAL %s -- job stopped, %s unchanged", exc, args.schema)
            return 1
        conn.commit()
        log.info("done: %s", ", ".join(f"{args.schema}.{t}={n}" for t, n in counts.items()))
        recoverable(conn, args.schema, args.silver_schema)
    return 0


if __name__ == "__main__":
    sys.exit(main())
