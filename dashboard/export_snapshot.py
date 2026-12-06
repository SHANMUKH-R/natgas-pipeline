"""Export what the site shows from the database into dashboard/snapshot/snapshot.json.

Read-only: one connection, opened with default_transaction_read_only=on, and only SELECTs run.
Every number on the question pages comes from the gold (serving) tables:

    gold.weekly_natgas     weekly series, Question 1 and Question 2
    gold.daily_natgas      day-by-day event views (Question 2 event, Question 3)
    gold.pm_forecast, gold.pm_implied_price    Question 4

The architecture page also shows row counts for every layer (COUNT(*) per table), and the
quality page is read from quality/quality_log.md. MongoDB document counts are optional: without
MONGODB_URI the counts of the previous snapshot are kept.

Usage:
    uv run python dashboard/export_snapshot.py
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT = Path(__file__).resolve().parent / "snapshot" / "snapshot.json"

LAGS = range(-4, 5)
CELL_BREAK = re.compile(r"\|(?=(?:[^`]*`[^`]*`)*[^`]*$)")  # a pipe that is not inside `code`
EVENTS = {
    "feb2021": ("Winter Storm Uri, February 2021", "2021-02-01", "2021-03-05"),
    "jan2026": ("January 2026 cold snap", "2025-12-15", "2026-02-27"),
}
GOLD_TABLES = ("weekly_natgas", "daily_natgas", "pm_forecast", "pm_implied_price")
COUNT_TABLES = {
    "bronze": ("cftc_cot_raw", "eia_series_raw", "noaa_degree_days_raw", "stooq_file_raw"),
    "silver": (
        "cftc_cot_weekly",
        "eia_spot_price_daily",
        "eia_storage_weekly",
        "noaa_degree_days_daily",
        "calendar_weekly",
        "pm_event",
        "pm_market",
        "pm_price",
        "stooq_ng_futures_daily",
    ),
    "gold": GOLD_TABLES,
}
WEEKLY_COLUMNS = (
    "week_ending, gas_season, hh_price, hh_week_high, hh_week_low, hh_log_return, wti_price, "
    "storage_new_report, storage_surprise_bcf, storage_week_hdd_anomaly, hdd_7d, "
    "hdd_7d_anomaly, ng_mm_net, ng_mm_net_pct_oi"
)
# Question 2: natural gas and WTI crude -> (column prefix, price move over the report's days)
MARKETS = {
    "natural gas": ("ng", "hh_log_return_cftc_window"),
    "WTI crude": ("wti", "wti_log_return_cftc_window"),
}
THROUGH_SQL = """
SELECT
    (SELECT MAX(week_ending) FROM gold.weekly_natgas) AS weekly_natgas,
    (SELECT MAX(calendar_day) FROM gold.daily_natgas WHERE hh_price IS NOT NULL) AS eia_prices,
    (SELECT MAX(storage_week) FROM gold.weekly_natgas) AS eia_storage,
    (SELECT MAX(calendar_day) FROM gold.daily_natgas WHERE hdd IS NOT NULL) AS noaa,
    (SELECT MAX(cftc_report_date) FROM gold.weekly_natgas) AS cftc,
    (SELECT MAX(price_date) FROM gold.pm_implied_price) AS prediction_markets,
    (SELECT MAX(futures_date) FROM gold.pm_implied_price) AS futures
"""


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
        options="-c default_transaction_read_only=on",
    )


def plain(value):
    """JSON-ready: dates as text, decimals as rounded floats, NaN as null."""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, float):
        return None if math.isnan(value) else round(value, 5)
    return value


def rows(cur, sql: str, params: tuple = ()) -> list[dict]:
    cur.execute(sql, params)
    names = [d.name for d in cur.description]
    return [{n: plain(v) for n, v in zip(names, r, strict=True)} for r in cur.fetchall()]


def missing_gold_tables(cur) -> list[str]:
    missing = []
    for table in GOLD_TABLES:
        cur.execute("SELECT to_regclass(%s)", (f"gold.{table}",))
        if cur.fetchone()[0] is None:
            missing.append(f"gold.{table}")
    return missing


def table_counts(cur) -> dict:
    out = {}
    for schema, tables in COUNT_TABLES.items():
        out[schema] = {}
        for table in tables:
            cur.execute(f"SELECT COUNT(*) FROM {schema}.{table}")
            out[schema][table] = cur.fetchone()[0]
    return out


def mongo_counts() -> dict:
    """Documents per collection in the MongoDB bronze database (raw prediction-market JSON).
    Optional: without access, the counts already in the snapshot file are kept."""
    try:
        import certifi
        from pymongo import MongoClient

        db = MongoClient(os.environ["MONGODB_URI"], tlsCAFile=certifi.where())["bronze"]
        return {name: db[name].estimated_document_count() for name in db.list_collection_names()}
    except Exception as exc:
        print(
            f"mongo counts not read ({type(exc).__name__}); keeping the last ones", file=sys.stderr
        )
        if OUT.exists():
            return json.loads(OUT.read_text()).get("counts", {}).get("mongo", {})
        return {}


def lag_correlations(reports: pd.DataFrame, prefix: str, window: str) -> list[dict]:
    """corr(position change at report t, price move over report week t + k), k = -4 .. +4.

    Position change = change in managed-money net position as % of open interest; price move =
    log return over the same days the position changed. Only chains of consecutive reports are
    used (a shutdown breaks the chain)."""
    change = 100 * reports[f"{prefix}_mm_net_change"] / reports[f"{prefix}_open_interest"]
    consecutive = reports["cftc_prev_report_date"] == reports["cftc_report_date"].shift(1)
    chain = (~consecutive).cumsum()
    out = []
    for k in LAGS:
        moved = reports.groupby(chain)[window].shift(-k)
        pair = pd.DataFrame({"x": change, "y": moved}).dropna()
        out.append({"lag": k, "r": round(float(pair["x"].corr(pair["y"])), 4), "n": len(pair)})
    return out


def question_2(cur) -> dict:
    columns = (
        "cftc_report_date",
        "cftc_prev_report_date",
        *(
            f"{prefix}_{name}"
            for prefix, _ in MARKETS.values()
            for name in ("mm_net_change", "open_interest")
        ),
        *(window for _, window in MARKETS.values()),
    )
    cur.execute(
        f"SELECT {', '.join(columns)} FROM gold.weekly_natgas WHERE cftc_new_report "
        f"ORDER BY week_ending"
    )
    reports = pd.DataFrame(cur.fetchall(), columns=columns)
    for column in columns[2:]:
        reports[column] = pd.to_numeric(reports[column])
    lags = {market: lag_correlations(reports, *args) for market, args in MARKETS.items()}
    n = next(x["n"] for x in lags["natural gas"] if x["lag"] == 0)
    return {"lags": lags, "reports": n, "noise": round(2 / math.sqrt(n), 4)}


def event_days(cur, start: str, end: str) -> list[dict]:
    return rows(
        cur,
        "SELECT calendar_day AS day, hh_price, hdd FROM gold.daily_natgas "
        "WHERE calendar_day BETWEEN %s AND %s ORDER BY calendar_day",
        (start, end),
    )


def quality_log() -> list[dict]:
    """One entry per row of the quality log tables: id, section, check, severity, result."""
    out, section = [], None
    for line in (REPO_ROOT / "quality" / "quality_log.md").read_text().splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
        cells = [c.strip() for c in CELL_BREAK.split(line)]
        if len(cells) >= 6 and re.fullmatch(r"[A-Z]+-\d+", cells[1]):
            severity = cells[3].split()[0].lower() if cells[3] else ""
            out.append(
                {
                    "id": cells[1],
                    "section": section,
                    "check": cells[2],
                    "severity": severity if severity in ("critical", "recoverable") else "other",
                    "result": cells[4],
                    "handling": cells[5],
                }
            )
    return out


def main() -> int:
    with connect() as conn, conn.cursor() as cur:
        missing = missing_gold_tables(cur)
        if missing:
            print(f"missing: {', '.join(missing)} -- run the gold jobs first", file=sys.stderr)
            return 1
        cur.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'gold' "
            "AND table_name = 'pm_implied_price'"
        )
        implied_columns = {r[0] for r in cur.fetchall()}
        flags = ", settling_contract, roll_window" if "roll_window" in implied_columns else ""
        first_day, last_day = EVENTS["jan2026"][1:]
        snapshot = {
            "meta": {
                "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "through": rows(cur, THROUGH_SQL)[0],
            },
            "counts": table_counts(cur),
            "weekly": rows(
                cur, f"SELECT {WEEKLY_COLUMNS} FROM gold.weekly_natgas ORDER BY week_ending"
            ),
            "q2": question_2(cur),
            "q2_event": {
                "days": event_days(cur, first_day, last_day),
                "positions": rows(
                    cur,
                    "SELECT cftc_report_date AS report_date, ng_mm_net AS mm_net "
                    "FROM gold.weekly_natgas WHERE cftc_new_report "
                    "AND cftc_report_date BETWEEN %s AND %s ORDER BY cftc_report_date",
                    (first_day, last_day),
                ),
            },
            "q3": {
                key: {"title": title, "days": event_days(cur, start, end)}
                for key, (title, start, end) in EVENTS.items()
            },
            "q4": {
                # the accuracy scores wait for the corrected build (contract flags present)
                "corrected_build": bool(flags),
                "implied": rows(
                    cur,
                    f"SELECT event_id, price_date, close_date, implied_median, futures_close, "
                    f"settlement_value{flags} FROM gold.pm_implied_price "
                    f"ORDER BY close_date, price_date",
                ),
                "forecast_rows": rows(
                    cur,
                    "SELECT platform, horizon_days, COUNT(*) AS n FROM gold.pm_forecast "
                    "GROUP BY platform, horizon_days ORDER BY platform, horizon_days",
                ),
            },
        }
    snapshot["counts"]["mongo"] = mongo_counts()
    snapshot["quality"] = quality_log()
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(snapshot, separators=(",", ":")) + "\n")
    print(f"wrote {OUT.relative_to(REPO_ROOT)} ({OUT.stat().st_size / 1024:.0f} KB)")
    print("through:", snapshot["meta"]["through"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
