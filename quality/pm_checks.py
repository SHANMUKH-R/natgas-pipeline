"""Quality checks for the prediction-market silver tables. Runs automatically at the end of
silver/jobs/pm_clean.py; can also be run on its own:

    uv run python quality/pm_checks.py                    # silver
    uv run python quality/pm_checks.py --schema scratch_rohan

Each check logs one line: QUALITY <check> <critical|recoverable> <PASS|WARN|FAIL> <counts>.
Critical checks that fail make the job exit 1; recoverable ones only log.

Checks:
    pm_silver_rowcount      critical     each table has rows for both platforms and, when the job
                                         passes its counts, exactly the rows it built
    pm_orphans              critical     every market has its event, every price its market
    pm_threshold_parsed     critical     every non-Up/Down market has a threshold
    pm_markets_without_prices recoverable markets with no daily price (empty or untraded history)
    pm_untraded_markets     recoverable  markets with zero volume
    pm_bid_ask_mid_days     recoverable  share of daily prices that are bid/ask midpoints
    pm_placeholder_050      recoverable  Polymarket histories whose first point is exactly 0.50
                                         (default price before trading; exclude in analysis)
    pm_unresolved_closed    recoverable  markets of closed events with no clean result
    pm_rule_types           recoverable  markets per rule type (touch / close_above / up_down);
                                         never compare across rules without this column
    pm_last_price_vs_result recoverable  resolved markets whose last daily probability points the
                                         other way (final move after the day's snapshot)
    pm_settlement_matches_result critical  every settled Kalshi market's result = (settlement_value
                                         > threshold); catches a mis-parsed strike or result
    pm_settlement_value     recoverable  settled Kalshi markets without a settlement value, and
                                         events whose markets disagree on it
    pm_empty_book_midpoints recoverable  Kalshi midpoints from an empty order book (spread > 0.50)
    pm_closed_early         recoverable  Polymarket markets that closed before their scheduled end
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TABLES = ("pm_event", "pm_market", "pm_price")
log = logging.getLogger("pm_checks")

ROWCOUNT_SQL = """
SELECT
    t.tbl,
    COUNT(*) FILTER (WHERE t.platform = 'kalshi') AS kalshi,
    COUNT(*) FILTER (WHERE t.platform = 'polymarket') AS polymarket
FROM (
    SELECT 'pm_event' AS tbl, platform FROM {s}.pm_event
    UNION ALL SELECT 'pm_market', platform FROM {s}.pm_market
    UNION ALL SELECT 'pm_price', platform FROM {s}.pm_price
) AS t
GROUP BY t.tbl
"""

ORPHANS_SQL = """
SELECT
    (SELECT COUNT(*) FROM {s}.pm_market AS m
        WHERE NOT EXISTS (SELECT 1 FROM {s}.pm_event AS e
            WHERE e.platform = m.platform AND e.event_id = m.event_id)),
    (SELECT COUNT(*) FROM {s}.pm_price AS p
        WHERE NOT EXISTS (SELECT 1 FROM {s}.pm_market AS m
            WHERE m.platform = p.platform AND m.market_id = p.market_id))
"""

THRESHOLD_SQL = """
SELECT COUNT(*) FROM {s}.pm_market WHERE rule_type <> 'up_down' AND threshold IS NULL
"""

NO_PRICES_SQL = """
SELECT m.platform, COUNT(*)
FROM {s}.pm_market AS m
WHERE NOT EXISTS (SELECT 1 FROM {s}.pm_price AS p
    WHERE p.platform = m.platform AND p.market_id = m.market_id)
GROUP BY m.platform ORDER BY m.platform
"""

UNTRADED_SQL = """
SELECT platform, COUNT(*) FILTER (WHERE NOT traded), COUNT(*)
FROM {s}.pm_market GROUP BY platform ORDER BY platform
"""

MIDPOINT_SQL = """
SELECT platform, COUNT(*) FILTER (WHERE price_source = 'bid_ask_mid'), COUNT(*)
FROM {s}.pm_price GROUP BY platform ORDER BY platform
"""

PLACEHOLDER_SQL = """
SELECT COUNT(*) FILTER (WHERE f.prob_yes = 0.5), COUNT(*)
FROM (
    SELECT DISTINCT ON (market_id) market_id, prob_yes
    FROM {s}.pm_price WHERE platform = 'polymarket'
    ORDER BY market_id, price_date
) AS f
"""

UNRESOLVED_SQL = """
SELECT COUNT(*)
FROM {s}.pm_market AS m
INNER JOIN {s}.pm_event AS e ON e.platform = m.platform AND e.event_id = m.event_id
WHERE e.closed AND m.resolved_yes IS NULL
"""

RULES_SQL = """
SELECT platform, rule_type, COUNT(*) FROM {s}.pm_market GROUP BY 1, 2 ORDER BY 1, 2
"""

LAST_PRICE_SQL = """
SELECT m.platform, COUNT(*), COUNT(*) FILTER (WHERE (lp.prob_yes >= 0.5) <> m.resolved_yes)
FROM {s}.pm_market AS m
INNER JOIN (
    SELECT DISTINCT ON (platform, market_id) platform, market_id, prob_yes
    FROM {s}.pm_price WHERE price_source = 'trade_price'
    ORDER BY platform, market_id, price_date DESC
) AS lp ON lp.platform = m.platform AND lp.market_id = m.market_id
WHERE m.resolved_yes IS NOT NULL
GROUP BY m.platform ORDER BY m.platform
"""


SETTLEMENT_SQL = """
SELECT
    COUNT(*) FILTER (WHERE resolved_yes IS NOT NULL),
    COUNT(*) FILTER (WHERE resolved_yes IS NOT NULL AND settlement_value IS NULL),
    COUNT(*) FILTER (
        WHERE resolved_yes IS NOT NULL AND (settlement_value > threshold) <> resolved_yes
    ),
    (SELECT COUNT(*) FROM (
        SELECT event_id FROM {s}.pm_market WHERE platform = 'kalshi'
        GROUP BY event_id HAVING COUNT(DISTINCT settlement_value) > 1
    ) AS e)
FROM {s}.pm_market
WHERE platform = 'kalshi'
"""


def _report(check: str, severity: str, ok: bool, detail: str) -> None:
    status = "PASS" if ok else ("FAIL" if severity == "critical" else "WARN")
    level = logging.INFO if ok else (logging.ERROR if severity == "critical" else logging.WARNING)
    log.log(level, "QUALITY %s %s %s %s", check, severity, status, detail)


def run_checks(conn, schema: str = "silver", expected: dict[str, int] | None = None) -> int:
    """Run the checks and log one line each. Returns 1 if a critical check failed, else 0."""
    failed = False
    with conn.cursor() as cur:

        def q(sql: str):
            cur.execute(sql.format(s=schema))
            return cur.fetchall()

        counts = {tbl: (k, p) for tbl, k, p in q(ROWCOUNT_SQL)}
        ok = all(min(counts.get(t, (0, 0))) > 0 for t in TABLES)
        if expected:
            ok &= all(sum(counts.get(t, (0, 0))) == n for t, n in expected.items())
        _report(
            "pm_silver_rowcount",
            "critical",
            ok,
            " ".join(f"{t}=kalshi:{c[0]}/polymarket:{c[1]}" for t, c in sorted(counts.items()))
            + (f" expected={expected}" if expected else ""),
        )
        failed |= not ok

        markets_no_event, prices_no_market = q(ORPHANS_SQL)[0]
        ok = markets_no_event == prices_no_market == 0
        _report(
            "pm_orphans",
            "critical",
            ok,
            f"markets_without_event={markets_no_event} prices_without_market={prices_no_market}",
        )
        failed |= not ok

        (missing,) = q(THRESHOLD_SQL)[0]
        _report("pm_threshold_parsed", "critical", missing == 0, f"missing_threshold={missing}")
        failed |= missing != 0

        rows = q(NO_PRICES_SQL)
        _report(
            "pm_markets_without_prices",
            "recoverable",
            not rows,
            " ".join(f"{p}={n}" for p, n in rows) or "0",
        )

        rows = q(UNTRADED_SQL)
        _report(
            "pm_untraded_markets",
            "recoverable",
            all(u == 0 for _, u, _ in rows),
            " ".join(f"{p}={u}/{n}" for p, u, n in rows),
        )

        rows = q(MIDPOINT_SQL)
        _report(
            "pm_bid_ask_mid_days",
            "recoverable",
            all(m == 0 for _, m, _ in rows),
            " ".join(f"{p}={m}/{n} ({100 * m / n:.1f}%)" for p, m, n in rows if n),
        )

        placeholder, histories = q(PLACEHOLDER_SQL)[0]
        _report(
            "pm_placeholder_050",
            "recoverable",
            placeholder == 0,
            f"first_point_050={placeholder} of {histories} polymarket histories",
        )

        (unresolved,) = q(UNRESOLVED_SQL)[0]
        _report(
            "pm_unresolved_closed",
            "recoverable",
            unresolved == 0,
            f"closed_event_markets_without_result={unresolved}",
        )

        rows = q(RULES_SQL)
        _report(
            "pm_rule_types",
            "recoverable",
            True,
            " ".join(f"{p}/{r}={n}" for p, r, n in rows),
        )

        rows = q(LAST_PRICE_SQL)
        _report(
            "pm_last_price_vs_result",
            "recoverable",
            all(d == 0 for _, _, d in rows),
            " ".join(f"{p}={d}/{n}" for p, n, d in rows),
        )
        settled, no_value, disagree, multi = q(SETTLEMENT_SQL)[0]
        _report(
            "pm_settlement_matches_result",
            "critical",
            disagree == 0,
            f"kalshi settled={settled} result_disagrees_with_value_vs_threshold={disagree}",
        )
        failed |= disagree != 0
        _report(
            "pm_settlement_value",
            "recoverable",
            no_value == 0 and multi == 0,
            f"settled_without_value={no_value} events_with_several_values={multi}",
        )
        empty_book, mids = q(
            "SELECT COUNT(*) FILTER (WHERE bid_ask_spread > 0.5), "
            "COUNT(*) FILTER (WHERE price_source = 'bid_ask_mid') FROM {s}.pm_price"
        )[0]
        _report(
            "pm_empty_book_midpoints",
            "recoverable",
            empty_book == 0,
            f"kalshi midpoint days with spread > 0.50: {empty_book} of {mids} (gold skips them)",
        )
        early, closed = q(
            "SELECT COUNT(*) FILTER (WHERE closed_time < period_end - INTERVAL '1 day'), "
            "COUNT(closed_time) FROM {s}.pm_market WHERE platform = 'polymarket'"
        )[0]
        _report(
            "pm_closed_early",
            "recoverable",
            early == 0,
            f"polymarket markets closed more than a day before period_end: {early} of {closed}",
        )
    return 1 if failed else 0


def main() -> int:
    import psycopg
    from dotenv import load_dotenv

    parser = argparse.ArgumentParser(description="prediction-market silver quality checks")
    parser.add_argument("--schema", default="silver")
    args = parser.parse_args()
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
        return run_checks(conn, schema=args.schema)


if __name__ == "__main__":
    sys.exit(main())
