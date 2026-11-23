# Prediction-market bronze: MongoDB Atlas collections

Owner: Rohan. Database `gas_project` on MongoDB Atlas (connection string in `.env` as
`MONGODB_URI`). Raw Kalshi and Polymarket responses are nested JSON with different shapes per
platform and per endpoint, so the raw layer is a document store rather than PostgreSQL tables.
The flattened copy lands in `silver` (`silver/jobs/pm_clean.py`).

Every document is one API response, stored as published inside an envelope:

| Field | Meaning |
|---|---|
| `source` | `kalshi` or `polymarket` |
| `endpoint` | which call: `events`, `historical-markets`, `live-candlesticks`, `historical-candlesticks`, `public-search`, `prices-history` |
| `key` | what the response is about (see below); with `endpoint`, identifies a version series |
| `request_url` | the exact URL called, so anyone can repeat it |
| `http_status` | e.g. 200 |
| `response_sha256` | hash of `response` as published (key order ignored) |
| `fetched_at` | UTC time of the call |
| `response` | the API's answer, unchanged |

| Collection | Written by | One document per | `key` |
|---|---|---|---|
| `kalshi_events_raw` | `bronze/jobs/kalshi_ingest.py` | page of `KXNATGASMON` events (markets nested) | request URL |
| `kalshi_historical_markets_raw` | `bronze/jobs/kalshi_ingest.py` | settled event's markets (`/historical`) | event ticker |
| `kalshi_candles_raw` | `bronze/jobs/kalshi_ingest.py` | market's daily candles | market ticker |
| `polymarket_search_raw` | `bronze/jobs/polymarket_ingest.py` | search page (events + markets nested) | request URL |
| `polymarket_prices_raw` | `bronze/jobs/polymarket_ingest.py` | market's daily price history | "Yes" token id |

Re-runs never delete: a response whose latest stored version (same `endpoint` + `key`) has the
same hash is skipped; a changed response is added as a new version. Silver reads only the newest
`fetched_at` per `endpoint` + `key`.

Documents from the first manual pull (2026-11-21) predate the envelope's `key` and
`response_sha256` fields (they carry `market` instead); they stay as the earliest versions.
