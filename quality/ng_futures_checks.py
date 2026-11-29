"""Quality checks for silver.stooq_ng_futures_daily (front-month NG futures, daily).

Run by silver/jobs/stooq_clean.py after each load; one QUALITY line per check:
    QUALITY <check> <critical|recoverable> <PASS|FAIL|WARN> <detail>
Critical:
    ng_futures_rowcount            rows in silver = rows the job built, and more than zero
    ng_futures_prices_positive     no zero or negative price (also a table CHECK)
Recoverable:
    ng_futures_gaps                gaps longer than 5 calendar days between trading days
    ng_futures_rolls               month-start rolls of the continuous contract (design caveat)
    ng_futures_kalshi_settlement   Kalshi "close above $X" results reproduced from the futures close
                              on each market's close date, vs the same test with Henry Hub spot
"""

from __future__ import annotations

import logging

log = logging.getLogger("ng_futures_checks")

SETTLEMENT_SQL = """
WITH kalshi AS (
    SELECT
        m.market_id,
        m.threshold,
        m.resolved_yes,
        m.settlement_value,
        (m.period_end AT TIME ZONE 'America/New_York')::DATE AS close_date
    FROM {pm}.pm_market AS m
    WHERE m.platform = 'kalshi' AND m.rule_type = 'close_above' AND m.resolved_yes IS NOT NULL
)
SELECT
    COUNT(*) AS markets,
    COUNT(*) FILTER (WHERE (f.close_price > k.threshold) = k.resolved_yes) AS futures_match,
    COUNT(*) FILTER (WHERE (s.price > k.threshold) = k.resolved_yes) AS spot_match,
    COUNT(*) FILTER (WHERE f.trade_date <> k.close_date) AS futures_not_same_day,
    COUNT(*) FILTER (WHERE (f.close_price > k.threshold) = (k.settlement_value > k.threshold))
        AS futures_side_of_strike,
    ROUND(AVG(ABS(f.close_price - k.settlement_value)), 4) AS mean_abs_gap
FROM kalshi AS k
LEFT JOIN LATERAL (
    SELECT y.trade_date, y.close_price FROM {s}.{t} AS y
    WHERE y.trade_date <= k.close_date ORDER BY y.trade_date DESC LIMIT 1
) AS f ON TRUE
LEFT JOIN LATERAL (
    SELECT e.price FROM silver.eia_spot_price_daily AS e
    WHERE e.commodity = 'natural_gas' AND e.price IS NOT NULL AND e.price_date <= k.close_date
    ORDER BY e.price_date DESC LIMIT 1
) AS s ON TRUE
"""


def _report(check: str, severity: str, ok: bool, detail: str) -> None:
    status = "PASS" if ok else ("FAIL" if severity == "critical" else "WARN")
    level = logging.INFO if ok else (logging.ERROR if severity == "critical" else logging.WARNING)
    log.log(level, "QUALITY %s %s %s %s", check, severity, status, detail)


def run_checks(
    conn,
    schema: str = "silver",
    expected: int | None = None,
    table: str = "stooq_ng_futures_daily",
    pm_schema: str = "silver",
) -> int:
    """Run the checks and log one line each. Returns 1 if a critical check failed, else 0."""
    failed = False
    with conn.cursor() as cur:

        def q(sql: str):
            cur.execute(sql.format(s=schema, t=table, pm=pm_schema))
            return cur.fetchall()

        n, first, last = q("SELECT COUNT(*), MIN(trade_date), MAX(trade_date) FROM {s}.{t}")[0]
        ok = n > 0 and (expected is None or n == expected)
        _report(
            "ng_futures_rowcount", "critical", ok, f"rows={n} expected={expected} {first}..{last}"
        )
        failed |= not ok

        bad = q(
            "SELECT COUNT(*) FROM {s}.{t} WHERE close_price <= 0 "
            "OR open_price <= 0 OR high_price <= 0 OR low_price <= 0"
        )[0][0]
        _report("ng_futures_prices_positive", "critical", bad == 0, f"non_positive_rows={bad}")
        failed |= bad > 0

        gaps = q(
            "SELECT trade_date - LAG(trade_date) OVER (ORDER BY trade_date) AS gap, trade_date "
            "FROM {s}.{t} ORDER BY gap DESC NULLS LAST LIMIT 3"
        )
        long_gaps = [f"{d} ({g} days)" for g, d in gaps if g and g > 5]
        _report(
            "ng_futures_gaps", "recoverable", not long_gaps, f"longest: {long_gaps or 'none > 5'}"
        )

        rolls = q("SELECT COUNT(DISTINCT DATE_TRUNC('month', trade_date)) FROM {s}.{t}")[0][0]
        _report(
            "ng_futures_rolls",
            "recoverable",
            False,
            f"continuous contract spans {rolls} months, about one roll each; a day-to-day change "
            "across a roll mixes two contracts (design caveat, see quality log)",
        )

        markets, fut, spot, not_same_day, _, gap = q(SETTLEMENT_SQL)[0]
        if markets:
            _report(
                "ng_futures_kalshi_settlement",
                "recoverable",
                fut == markets,
                f"futures reproduce {fut}/{markets} Kalshi results ({100 * fut / markets:.1f}%), "
                f"Henry Hub spot {spot}/{markets} ({100 * spot / markets:.1f}%); "
                f"{not_same_day} markets used an earlier futures day; "
                f"mean |futures close - Kalshi settlement value| = {gap}",
            )
    return 1 if failed else 0
