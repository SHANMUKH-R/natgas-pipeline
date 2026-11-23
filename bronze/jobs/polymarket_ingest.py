"""Polymarket natural gas markets -> MongoDB Atlas (database gas_project), stored as published.

Pulls every natural gas event from Polymarket's public REST APIs (no key):
    search pages     gamma-api /public-search?q=Natural Gas (NG)&page=N   (events + nested markets)
    price history    clob /prices-history?market=<yes token>&interval=max&fidelity=1440 (daily)
Each response is saved untouched under data/polymarket/ (upload to the shared Drive folder) and
stored in MongoDB inside an envelope:
    {source, endpoint, key, request_url, http_status, response_sha256, fetched_at, response}
Collections: polymarket_search_raw (key = request url), polymarket_prices_raw (key = token id).
Search pages are kept whole, including any events that are not about natural gas or repeat on
another page; filtering and de-duplication happen in silver (silver/jobs/pm_clean.py).

Usage:
    make run JOB=bronze/jobs/polymarket_ingest.py
    uv run python bronze/jobs/polymarket_ingest.py --dry-run              # no database
    uv run python bronze/jobs/polymarket_ingest.py --dry-run --max-markets 5

Critical (job stops, nothing is stored):
    - a request fails (HTTP error / timeout after retries) or is not JSON
    - a response is missing the field we read (events / history): the API changed
    - the search finds no natural gas events
    - a market's clobTokenIds is not a JSON list (we could not fetch its prices)
Recoverable (counted and logged):
    - a market with no token ids (no price history to fetch)
    - an empty price history (new or untraded market)
Re-runs: a document whose latest stored version (same key) has the same sha256 is skipped;
a changed response is stored as a new version. Nothing is deleted. Silver reads only the
latest version of each key.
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
from urllib.parse import quote

import requests

GAMMA_URL = "https://gamma-api.polymarket.com"
CLOB_URL = "https://clob.polymarket.com"
QUERY = "Natural Gas (NG)"
TITLE_MARKER = "Natural Gas"
PAUSE_SECONDS = 0.15
MAX_PAGES = 50  # safety stop for the search loop
REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data" / "polymarket"
SEARCH, PRICES = "polymarket_search_raw", "polymarket_prices_raw"

log = logging.getLogger("polymarket_ingest")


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


def search_url(page: int) -> str:
    params = f"q={quote(QUERY)}&limit_per_type=50&events_status=all&page={page}"
    return f"{GAMMA_URL}/public-search?{params}"


def prices_url(token: str) -> str:
    return f"{CLOB_URL}/prices-history?market={token}&interval=max&fidelity=1440"


def gas_events(page_events: list[dict]) -> dict[str, dict]:
    """Natural gas events on one search page, by event id."""
    return {str(e["id"]): e for e in page_events if TITLE_MARKER in (e.get("title") or "")}


def yes_token(market: dict) -> str | None:
    """First id in clobTokenIds (the "Yes" / "Up" side). Polymarket sends the list as text."""
    raw = market.get("clobTokenIds")
    if not raw:
        return None
    try:
        tokens = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise CriticalError(
            f"market {market.get('id')}: clobTokenIds is not JSON: {raw!r}"
        ) from exc
    if not isinstance(tokens, list):
        raise CriticalError(f"market {market.get('id')}: clobTokenIds is not a list: {raw!r}")
    return str(tokens[0]) if tokens else None


def envelope(endpoint: str, key: str, url: str, status: int, body) -> dict:
    return {
        "source": "polymarket",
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
    """Every response for natural gas as {collection: [envelope, ...]}."""
    docs = {SEARCH: [], PRICES: []}
    events: dict[str, dict] = {}
    for page in range(1, MAX_PAGES + 1):
        url = search_url(page)
        status, body = get_json(session, url)
        found = gas_events(body.get("events") or []) if isinstance(body, dict) else {}
        docs[SEARCH].append(envelope("public-search", url, url, status, body))
        save_original(f"search_page_{page:02d}", body)
        before = len(events)
        for event_id, event in found.items():  # keep the first copy of a repeated event
            events.setdefault(event_id, event)
        if not found or len(events) == before:  # no new natural gas events: last page
            break
    if not events:
        raise CriticalError(f"search for {QUERY!r} found no natural gas events")

    markets = [m for e in events.values() for m in (e.get("markets") or [])]
    log.info("%d search pages, %d natural gas events, %d markets", page, len(events), len(markets))

    for i, market in enumerate(markets[:max_markets], 1):
        token = yes_token(market)
        if token is None:
            issues["market_without_token"] += 1
            continue
        url = prices_url(token)
        status, body = get_json(session, url)
        if not require(body, "history", url):
            issues["empty_price_history"] += 1
        docs[PRICES].append(envelope("prices-history", token, url, status, body))
        save_original(f"prices_{token}", body)
        if i % 100 == 0:
            log.info("price histories %d/%d", i, len(markets))
    return docs


def connect():
    import certifi
    from dotenv import load_dotenv
    from pymongo import MongoClient

    load_dotenv(REPO_ROOT / ".env")
    return MongoClient(os.environ["MONGODB_URI"], tlsCAFile=certifi.where())["gas_project"]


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
    parser.add_argument("--max-markets", type=int, help="only fetch prices for the first N")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    try:
        issues: Counter = Counter()
        docs = fetch(requests.Session(), args.max_markets, issues)
        for name, count in sorted(issues.items()):
            log.info("QUALITY polymarket_%s recoverable WARN %d", name, count)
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
