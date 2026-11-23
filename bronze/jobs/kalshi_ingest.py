"""Kalshi natural gas markets -> MongoDB Atlas (database bronze), stored as published.

Pulls the monthly natural gas series KXNATGASMON from Kalshi's public REST API (no key):
    events               /events?series_ticker=KXNATGASMON&with_nested_markets=true
    settled markets      /historical/markets?event_ticker=...   (events whose markets are no
                         longer nested: Kalshi serves settled markets from /historical)
    daily candles        /series/KXNATGASMON/markets/<ticker>/candlesticks  (open markets)
                         /historical/markets/<ticker>/candlesticks          (settled markets)
Each response is saved untouched under data/kalshi/ (upload to the shared Drive folder) and
stored in MongoDB inside an envelope:
    {source, endpoint, key, request_url, http_status, response_sha256, fetched_at, response}
Collections: kalshi_events_raw (key = request url), kalshi_historical_markets_raw
(key = event ticker), kalshi_candles_raw (key = market ticker).
Flattening into silver happens in silver/jobs/pm_clean.py.

Usage:
    make run JOB=bronze/jobs/kalshi_ingest.py
    uv run python bronze/jobs/kalshi_ingest.py --dry-run              # fetch + count, no database
    uv run python bronze/jobs/kalshi_ingest.py --dry-run --max-markets 5

Critical (job stops, nothing is stored):
    - a request fails (HTTP error / timeout after retries) or is not JSON
    - a response is missing the field we read (events / markets / candlesticks): the API changed
    - the series returns no events, or no markets at all
Recoverable (counted and logged):
    - an event with no nested markets (fetched from /historical instead)
    - a market whose candle response has no candles
Re-runs: a document whose latest stored version (same key) has the same sha256 is skipped;
a changed response (e.g. an open market's newest candle) is stored as a new version.
Nothing is deleted. Silver reads only the latest version of each key.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import logging
import os
import sys
import time
from collections import Counter
from pathlib import Path

import requests

BASE_URL = "https://api.elections.kalshi.com/trade-api/v2"
SERIES = "KXNATGASMON"
DAY_MINUTES = 1440
DAY_SECONDS = 86_400
PAUSE_SECONDS = 0.15
REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data" / "kalshi"
EVENTS, HISTORICAL, CANDLES = (
    "kalshi_events_raw",
    "kalshi_historical_markets_raw",
    "kalshi_candles_raw",
)

log = logging.getLogger("kalshi_ingest")


class CriticalError(Exception):
    """A problem that must stop the job."""


def response_sha(body) -> str:
    """Hash of a response as published (key order does not matter)."""
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def require(body, field: str, url: str):
    """The list stored under `field`; stop if the API no longer returns it."""
    if not isinstance(body, dict) or not isinstance(body.get(field), list):
        raise CriticalError(f"response has no '{field}' list: {url}")
    return body[field]


def to_unix(iso: str) -> int:
    return int(dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())


def candle_url(ticker: str, settled: bool, open_time: str, close_time: str, now: int) -> str:
    """Daily candles from a market's opening to the day after its close (or now, while open)."""
    path = f"historical/markets/{ticker}" if settled else f"series/{SERIES}/markets/{ticker}"
    # Each daily candle ends at midnight ET after its day, so the settlement-day candle ends
    # after the 5 PM close: ask for one extra day or it is never returned.
    start, end = to_unix(open_time), min(now, to_unix(close_time) + DAY_SECONDS)
    return (
        f"{BASE_URL}/{path}/candlesticks"
        f"?start_ts={start}&end_ts={end}&period_interval={DAY_MINUTES}"
    )


def envelope(endpoint: str, key: str, url: str, status: int, body) -> dict:
    return {
        "source": "kalshi",
        "endpoint": endpoint,
        "key": key,
        "request_url": url,
        "http_status": status,
        "response_sha256": response_sha(body),
        "fetched_at": dt.datetime.now(dt.UTC),
        "response": body,
    }


def get_json(session: requests.Session, url: str):
    for attempt in range(3):
        try:
            resp = session.get(url, timeout=30)
            if resp.status_code == 429:  # rate limited: back off and retry
                time.sleep(2 * (attempt + 1))
                continue
            resp.raise_for_status()
            body = resp.json()
        except (requests.RequestException, ValueError) as exc:
            raise CriticalError(f"request failed for {url}: {exc}") from exc
        time.sleep(PAUSE_SECONDS)
        return resp.status_code, body
    raise CriticalError(f"still rate limited after 3 tries: {url}")


def save_original(name: str, body) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / f"{name}.json").write_text(json.dumps(body, ensure_ascii=False))


def fetch(session: requests.Session, max_markets: int | None, issues: Counter):
    """Every response for the series as {collection: [envelope, ...]}."""
    docs = {EVENTS: [], HISTORICAL: [], CANDLES: []}
    events, cursor = [], ""
    while True:
        url = f"{BASE_URL}/events?series_ticker={SERIES}&with_nested_markets=true&limit=200"
        if cursor:
            url += f"&cursor={cursor}"
        status, body = get_json(session, url)
        page = require(body, "events", url)
        docs[EVENTS].append(envelope("events", url, url, status, body))
        save_original(f"events_{len(docs[EVENTS]):02d}", body)
        events += page
        cursor = body.get("cursor")
        if not cursor or not page:
            break
    if not events:
        raise CriticalError(f"series {SERIES} returned no events")

    markets = []  # (market, settled)
    for event in events:
        nested = event.get("markets") or []
        if nested:
            markets += [(m, False) for m in nested]
            continue
        issues["event_without_nested_markets"] += 1
        ticker = event["event_ticker"]
        url = f"{BASE_URL}/historical/markets?event_ticker={ticker}&limit=200"
        status, body = get_json(session, url)
        found = require(body, "markets", url)
        docs[HISTORICAL].append(envelope("historical-markets", ticker, url, status, body))
        save_original(f"historical_{ticker}", body)
        markets += [(m, True) for m in found]
    if not markets:
        raise CriticalError(f"series {SERIES} has events but no markets")
    log.info("%d events, %d markets", len(events), len(markets))

    now = int(time.time())
    for i, (market, settled) in enumerate(markets[:max_markets], 1):
        ticker = market["ticker"]
        url = candle_url(ticker, settled, market["open_time"], market["close_time"], now)
        status, body = get_json(session, url)
        if not require(body, "candlesticks", url):
            issues["market_without_candles"] += 1
        endpoint = "historical-candlesticks" if settled else "live-candlesticks"
        docs[CANDLES].append(envelope(endpoint, ticker, url, status, body))
        save_original(f"candles_{ticker}", body)
        if i % 50 == 0:
            log.info("candles %d/%d", i, len(markets))
    return docs


def connect():
    import certifi
    from dotenv import load_dotenv
    from pymongo import MongoClient

    load_dotenv(REPO_ROOT / ".env")
    return MongoClient(os.environ["MONGODB_URI"], tlsCAFile=certifi.where())["bronze"]


def new_versions(collection, docs: list[dict]) -> list[dict]:
    """Documents whose key has no stored version with the same hash yet."""
    pipeline = [
        {"$sort": {"fetched_at": -1}},
        {
            "$group": {
                "_id": {"endpoint": "$endpoint", "key": "$key"},
                "sha": {"$first": "$response_sha256"},
            }
        },
    ]
    latest = {
        (g["_id"]["endpoint"], g["_id"]["key"]): g["sha"] for g in collection.aggregate(pipeline)
    }
    return [d for d in docs if latest.get((d["endpoint"], d["key"])) != d["response_sha256"]]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="fetch + count, no database")
    parser.add_argument("--max-markets", type=int, help="only fetch candles for the first N")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    try:
        issues: Counter = Counter()
        docs = fetch(requests.Session(), args.max_markets, issues)
        for name, count in sorted(issues.items()):
            log.info("QUALITY kalshi_%s recoverable WARN %d", name, count)
        summary = ", ".join(f"{k}={len(v)}" for k, v in docs.items())
        if args.dry_run:
            log.info("done (dry run, nothing stored): %s", summary)
            return 0
        db = connect()
        for name, batch in docs.items():
            fresh = new_versions(db[name], batch)
            if fresh:
                db[name].insert_many(fresh)
            log.info("%s: %d stored, %d unchanged", name, len(fresh), len(batch) - len(fresh))
        return 0
    except CriticalError as exc:
        log.error("CRITICAL %s -- job stopped", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
