"""MongoDB prediction-market bronze -> silver.pm_event, silver.pm_market, silver.pm_price.

Reads the latest stored version of each MongoDB document in database bronze (written by
bronze/jobs/kalshi_ingest.py and bronze/jobs/polymarket_ingest.py), flattens the nested JSON
and upserts three tables:
    pm_event   one row per natural gas event (question family)
    pm_market  one row per market, with threshold, direction and rule type parsed out
    pm_price   one row per market per day (Eastern-time date), probability of Yes / Up
Kalshi:      events (+ settled markets from /historical), daily candles. A day's price is the
             traded close; with no trade, the midpoint of the closing bid and ask.
Polymarket:  search pages (events + nested markets), daily price histories.

Usage:
    make run JOB=silver/jobs/pm_clean.py
    uv run python silver/jobs/pm_clean.py --schema scratch_rohan    # test in a scratch schema

Critical (job stops, silver is not changed):
    - bronze has no Kalshi or no Polymarket events
    - a non-Up/Down Polymarket market whose threshold cannot be read from the question
    - a Polymarket list field (outcomes, outcomePrices, clobTokenIds) that is not a JSON list
    - a price history or candle set for a market that is not in the market list
    - a probability outside 0..1, or two rows with the same key
Recoverable (counted and logged, rows still written):
    - Kalshi events whose markets come from /historical
    - Kalshi days priced from the bid/ask midpoint; days with neither trade nor quotes (no row)
    - empty Polymarket price histories (no rows); several points on one day (last one kept)
    - a closed market without a clean 0/1 result (resolved_yes NULL)
After loading, all checks in quality/pm_checks.py run and log their counts.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import logging
import os
import re
import sys
from collections import Counter
from pathlib import Path
from zoneinfo import ZoneInfo

REPO_ROOT = Path(__file__).resolve().parents[2]
TABLES = ("pm_event", "pm_market", "pm_price")
EASTERN = ZoneInfo("America/New_York")
POLY_THRESHOLD = re.compile(r"hit \((HIGH|LOW)\) \$([\d.]+)", re.IGNORECASE)
COLUMNS = {
    "pm_event": (
        "platform",
        "event_id",
        "event_ref",
        "title",
        "period_type",
        "period_start",
        "period_end",
        "closed",
        "volume",
    ),
    "pm_market": (
        "platform",
        "market_id",
        "event_id",
        "question",
        "threshold",
        "direction",
        "rule_type",
        "period_start",
        "period_end",
        "resolved_yes",
        "volume",
        "traded",
        "yes_token_id",
        "rules_text",
        "settlement_value",
        "closed_time",
    ),
    "pm_price": (
        "platform",
        "market_id",
        "price_date",
        "prob_yes",
        "price_source",
        "bid_ask_spread",
    ),
}
KEYS = {
    "pm_event": ("platform", "event_id"),
    "pm_market": ("platform", "market_id"),
    "pm_price": ("platform", "market_id", "price_date"),
}

log = logging.getLogger("pm_clean")


class CriticalError(Exception):
    """A problem that must stop the job."""


# ---------- small parsers (unit-tested) ----------


def to_num(raw) -> float | None:
    try:
        return None if raw in (None, "") else float(raw)
    except (TypeError, ValueError):
        return None


def to_ts(raw: str | None) -> dt.datetime | None:
    return dt.datetime.fromisoformat(raw.replace("Z", "+00:00")) if raw else None


def eastern_date(unix_seconds: int) -> dt.date:
    return dt.datetime.fromtimestamp(unix_seconds, dt.UTC).astimezone(EASTERN).date()


def text_list(raw, field: str, market_id) -> list:
    """Polymarket sends lists as JSON text, e.g. '["Yes", "No"]'."""
    if raw in (None, ""):
        return []
    try:
        value = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise CriticalError(f"market {market_id}: {field} is not JSON: {raw!r}") from exc
    if not isinstance(value, list):
        raise CriticalError(f"market {market_id}: {field} is not a list: {raw!r}")
    return value


def poly_period_type(title: str) -> str:
    if "Up or Down" in title:
        return "day"
    return "week" if "Week" in title else "month"


def candle_close(part: dict | None):
    """Live candles name the field close_dollars, historical candles call it close."""
    part = part or {}
    return part.get("close_dollars", part.get("close"))


def candle_price(candle: dict) -> tuple[float, str, float | None] | None:
    """(probability, source, bid/ask spread) for one Kalshi daily candle, or None if nothing
    traded or quoted. The spread is kept for midpoints only: an empty order book (bid about
    0.01, ask about 0.99) gives a midpoint near 0.50 that is not a forecast."""
    close = candle_close(candle.get("price"))
    if close is not None:
        return float(close), "trade_price", None
    bid, ask = candle_close(candle.get("yes_bid")), candle_close(candle.get("yes_ask"))
    if bid is not None and ask is not None:
        return (float(bid) + float(ask)) / 2, "bid_ask_mid", round(float(ask) - float(bid), 4)
    return None


def daily_last(points: list[tuple[dt.date, float]]) -> dict[dt.date, float]:
    """Keep the last value of each day (points are in time order)."""
    out: dict[dt.date, float] = {}
    for day, value in points:
        out[day] = value
    return out


# ---------- reading bronze (latest version of each document) ----------


def doc_key(doc: dict) -> str:
    """Version-series key. Documents from the first manual pull carry `market`, not `key`."""
    return doc.get("key") or doc.get("market") or doc["request_url"]


def latest_docs(collection) -> list[dict]:
    newest: dict[str, dict] = {}
    for doc in collection.find({}, {"_id": 0}):
        key = doc_key(doc)
        if key not in newest or doc["fetched_at"] > newest[key]["fetched_at"]:
            newest[key] = doc
    return list(newest.values())


# ---------- flattening ----------


def polymarket_rows(search_docs: list[dict], price_docs: list[dict], issues: Counter):
    events, markets, prices = {}, {}, []
    for doc in sorted(search_docs, key=lambda d: d["request_url"]):
        for e in (doc["response"] or {}).get("events") or []:
            title = e.get("title") or ""
            if "Natural Gas" not in title:
                continue
            event_id = str(e["id"])
            if event_id in events:
                issues["polymarket_event_repeated_across_pages"] += 1
                continue
            events[event_id] = (
                "polymarket",
                event_id,
                e.get("slug"),
                title,
                poly_period_type(title),
                to_ts(e.get("startDate")),
                to_ts(e.get("endDate")),
                bool(e.get("closed")),
                to_num(e.get("volume")),
            )
            for m in e.get("markets") or []:
                markets[str(m["id"])] = polymarket_market(m, e, issues)
    by_token = {m["yes_token_id"]: k for k, m in markets.items() if m["yes_token_id"]}
    for doc in price_docs:
        token = doc_key(doc)
        history = (doc["response"] or {}).get("history") or []
        if not history:
            issues["polymarket_empty_price_history"] += 1
            continue
        if token not in by_token:
            raise CriticalError(f"price history for token {token} has no market in the search data")
        days = daily_last([(eastern_date(p["t"]), float(p["p"])) for p in history])
        if len(days) < len(history):
            issues["polymarket_several_points_one_day"] += len(history) - len(days)
        prices += [
            ("polymarket", by_token[token], d, p, "trade_price", None) for d, p in days.items()
        ]
    return list(events.values()), [tuple(m.values()) for m in markets.values()], prices


def polymarket_market(m: dict, e: dict, issues: Counter) -> dict:
    market_id, question = str(m["id"]), m.get("question") or ""
    outcomes = text_list(m.get("outcomes"), "outcomes", market_id)
    final = text_list(m.get("outcomePrices"), "outcomePrices", market_id)
    tokens = text_list(m.get("clobTokenIds"), "clobTokenIds", market_id)
    up_down = outcomes[:2] == ["Up", "Down"]
    hit = POLY_THRESHOLD.search(question)
    if up_down:
        issues["polymarket_up_down_market"] += 1
    elif not hit:
        raise CriticalError(f"market {market_id}: no threshold in question {question!r}")
    resolved = None
    if m.get("closed"):
        if final[:1] in (["1"], ["0"]):
            resolved = final[0] == "1"
        else:
            issues["polymarket_closed_without_clean_result"] += 1
    volume = to_num(m.get("volume"))
    return {
        "platform": "polymarket",
        "market_id": market_id,
        "event_id": str(e["id"]),
        "question": question,
        "threshold": None if up_down else float(hit.group(2)),
        "direction": "up" if up_down else hit.group(1).lower(),
        "rule_type": "up_down" if up_down else "touch",
        "period_start": to_ts(e.get("startDate")),
        "period_end": to_ts(m.get("endDate") or e.get("endDate")),
        "resolved_yes": resolved,
        "volume": volume,
        "traded": bool(volume and volume > 0),
        "yes_token_id": str(tokens[0]) if tokens else None,
        "rules_text": m.get("description"),
        "settlement_value": None,  # Polymarket does not publish the price it resolved on
        # when the market actually closed: a touch market resolves as soon as the level is hit,
        # often days before its scheduled end
        "closed_time": to_ts(m.get("closedTime")) if m.get("closed") else None,
    }


def kalshi_rows(event_docs, historical_docs, candle_docs, issues: Counter):
    historical: dict[str, dict[str, dict]] = {}  # event ticker -> market ticker -> market
    for doc in sorted(historical_docs, key=lambda d: d["fetched_at"]):  # newest wins
        for m in (doc["response"] or {}).get("markets") or []:
            historical.setdefault(m["event_ticker"], {})[m["ticker"]] = m
    events, markets, prices = [], {}, []
    for doc in event_docs:
        for e in (doc["response"] or {}).get("events") or []:
            nested = e.get("markets") or []
            if not nested:
                nested = list(historical.get(e["event_ticker"], {}).values())
                issues["kalshi_event_markets_from_historical"] += 1
            first = nested[0] if nested else {}
            events.append(
                (
                    "kalshi",
                    e["event_ticker"],
                    e.get("series_ticker"),
                    e.get("title") or e["event_ticker"],
                    "month",
                    to_ts(first.get("open_time")),
                    to_ts(e.get("strike_date") or first.get("close_time")),
                    bool(nested)
                    and all(m.get("status") in ("finalized", "settled") for m in nested),
                    sum(to_num(m.get("volume_fp")) or 0 for m in nested),
                )
            )
            for m in nested:
                volume = to_num(m.get("volume_fp"))
                # expiration_value: the futures price the market settled on; settled markets
                # in /events can leave it blank while /historical has it
                settled = to_num(m.get("expiration_value")) or to_num(
                    historical.get(e["event_ticker"], {})
                    .get(m["ticker"], {})
                    .get("expiration_value")
                )
                if not (volume and volume > 0):
                    issues["kalshi_market_never_traded"] += 1
                markets[m["ticker"]] = (
                    "kalshi",
                    m["ticker"],
                    e["event_ticker"],
                    m.get("title"),
                    to_num(m.get("floor_strike")),
                    "above",
                    "close_above",
                    to_ts(m.get("open_time")),
                    to_ts(m.get("close_time")),
                    {"yes": True, "no": False}.get(m.get("result")),
                    volume,
                    bool(volume and volume > 0),
                    None,
                    m.get("rules_primary"),
                    settled,
                    None,  # Kalshi markets close at their scheduled close_time (period_end)
                )
    for doc in candle_docs:
        ticker = doc_key(doc)
        if ticker not in markets:
            raise CriticalError(f"candles for {ticker} have no market in the event data")
        for candle in (doc["response"] or {}).get("candlesticks") or []:
            priced = candle_price(candle)
            if priced is None:
                issues["kalshi_day_without_trade_or_quotes"] += 1
                continue
            if priced[1] == "bid_ask_mid":
                issues["kalshi_day_priced_from_bid_ask_mid"] += 1
            # end_period_ts is midnight ET at the END of the candle's day: step back 1 second
            day = eastern_date(candle["end_period_ts"] - 1)
            prices.append(("kalshi", ticker, day, *priced))
    return events, list(markets.values()), prices


def validate(rows: dict[str, list[tuple]]) -> None:
    """Fail loudly on duplicate keys or probabilities outside 0..1 before touching the database."""
    for table, data in rows.items():
        idx = [COLUMNS[table].index(c) for c in KEYS[table]]
        keys = Counter(tuple(r[i] for i in idx) for r in data)
        dups = [k for k, n in keys.items() if n > 1]
        if dups:
            raise CriticalError(f"{table}: {len(dups)} duplicate keys, e.g. {dups[0]}")
    bad = [r for r in rows["pm_price"] if not 0 <= r[3] <= 1]
    if bad:
        raise CriticalError(f"pm_price: {len(bad)} probabilities outside 0..1, e.g. {bad[0]}")


def build_rows(mdb) -> tuple[dict[str, list[tuple]], Counter]:
    issues: Counter = Counter()
    k_events, k_hist, k_candles = (
        latest_docs(mdb.kalshi_events_raw),
        latest_docs(mdb.kalshi_historical_markets_raw),
        latest_docs(mdb.kalshi_candles_raw),
    )
    p_search, p_prices = (
        latest_docs(mdb.polymarket_search_raw),
        latest_docs(mdb.polymarket_prices_raw),
    )
    if not k_events or not p_search:
        raise CriticalError(
            "bronze has no Kalshi or no Polymarket events -- run the ingest jobs first"
        )
    ke, km, kp = kalshi_rows(k_events, k_hist, k_candles, issues)
    pe, pm, pp = polymarket_rows(p_search, p_prices, issues)
    rows = {"pm_event": ke + pe, "pm_market": km + pm, "pm_price": kp + pp}
    validate(rows)
    return rows, issues


# ---------- loading ----------


def ddl_for(table: str, schema: str) -> str:
    return (
        (REPO_ROOT / "silver" / "tables" / f"{table}.sql")
        .read_text()
        .replace("silver.", f"{schema}.")
    )


def upsert(conn, rows: dict[str, list[tuple]], schema: str) -> None:
    """Parents first (events, markets, prices), all in one transaction."""
    with conn.cursor() as cur:
        if schema.startswith("scratch_"):
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
        for table in TABLES:
            cur.execute(ddl_for(table, schema))
        for table in TABLES:
            cols = ", ".join(COLUMNS[table])
            keys = ", ".join(KEYS[table])
            updates = ", ".join(
                f"{c} = EXCLUDED.{c}" for c in COLUMNS[table] if c not in KEYS[table]
            )
            cur.execute(
                f"CREATE TEMP TABLE {table}_stage (LIKE {schema}.{table} INCLUDING DEFAULTS) "
                "ON COMMIT DROP"
            )
            with cur.copy(f"COPY {table}_stage ({cols}) FROM STDIN") as copy:
                for row in rows[table]:
                    copy.write_row(row)
            cur.execute(
                f"INSERT INTO {schema}.{table} ({cols}) SELECT {cols} FROM {table}_stage "
                f"ON CONFLICT ({keys}) DO UPDATE SET {updates}, updated_at = NOW()"
            )
    conn.commit()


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


def connect_mongo():
    import certifi
    from dotenv import load_dotenv
    from pymongo import MongoClient

    load_dotenv(REPO_ROOT / ".env")
    return MongoClient(os.environ["MONGODB_URI"], tlsCAFile=certifi.where())["bronze"]


def load_checks():
    """Import quality/pm_checks.py (the repo is not a package)."""
    spec = importlib.util.spec_from_file_location(
        "pm_checks", REPO_ROOT / "quality" / "pm_checks.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--schema", default="silver", help="target schema (scratch_<name> to test)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.schema != "silver" and not args.schema.startswith("scratch_"):
        log.error("CRITICAL --schema must be silver or scratch_<name> -- job stopped")
        return 1

    try:
        rows, issues = build_rows(connect_mongo())
    except CriticalError as exc:
        log.error("CRITICAL %s -- job stopped, %s unchanged", exc, args.schema)
        return 1
    for issue, n in sorted(issues.items()):
        log.warning("RECOVERABLE %s: %d", issue, n)
    with connect_pg() as conn:
        upsert(conn, rows, args.schema)
        log.info(
            "done: %s",
            ", ".join(f"{args.schema}.{t}={len(rows[t])}" for t in TABLES),
        )
        expected = {t: len(rows[t]) for t in TABLES}
        return load_checks().run_checks(conn, schema=args.schema, expected=expected)


if __name__ == "__main__":
    sys.exit(main())
