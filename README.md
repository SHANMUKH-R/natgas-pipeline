# natgas-pipeline

95-815 Data Engineering · Team 5 (Section B2) · **What really moves natural gas prices?**
Pipeline integrating CFTC trader positions, EIA prices/storage, NOAA degree days and
Kalshi/Polymarket odds into PostgreSQL (Supabase) + MongoDB Atlas.

**Read [rules.md](rules.md) first** — data rules, secrets, naming, and the push workflow.

## Setup (once)

```
git clone git@github.com:SHANMUKH-R/natgas-pipeline.git
cd natgas-pipeline
make setup               # needs uv: https://docs.astral.sh/uv/
make hooks               # git pre-commit hooks: ruff, sqlfluff, secret + large-file guards
cp .env.example .env     # fill in the values Shanmukh sent you privately
```

## Workflow

`main` is protected by a pre-commit hook: work on a branch, push it, open a PR; CI
(`.github/workflows/ci.yml`) runs `make check` + unit tests; Shanmukh reviews and merges.

```
git switch -c cftc-ingest     # <source>-<what>
...commit...
git push -u origin cftc-ingest
gh pr create
```

## Layers

| Schema | Meaning | Course term |
|--------|---------|-------------|
| `bronze` | as published, nothing rejected | raw layer |
| `silver` | typed, deduplicated, cleaned, JSON flattened | cleaned / staging layer |
| `gold` | analysis-ready serving tables (M3) | serving layer |

Raw prediction-market JSON lives in MongoDB Atlas; its flattened copy lands in `silver`.

## Commands

```
make help                                   # list everything
make run JOB=bronze/jobs/cftc_ingest.py     # run one job
make check                                  # format check + lint (before every push)
make test
```

## What each file does, and the order to run them

Every job runs the same way: `make run JOB=<path>`. Every job is safe to re-run. Bronze skips a
record it already holds and keeps a changed one as a new version; silver and gold jobs bring
their tables up to date in one transaction.
Each job runs its quality checks before it commits and stops without writing when a critical
check fails. Table definitions are in `<layer>/tables/`, one `.sql` file per table, with the
meaning of every column in the header comment.

Run the steps in this order. Jobs inside one step do not depend on each other.

**Step 1. Ingest: source to bronze, stored as published**

| Run | What it fetches | Writes |
|-----|-----------------|--------|
| `bronze/jobs/cftc_ingest.py` | CFTC Commitments of Traders, natural gas and WTI contracts | `bronze.cftc_cot_raw` |
| `bronze/jobs/eia_ingest.py` | EIA Henry Hub and WTI daily spot prices, weekly Lower 48 storage (needs `EIA_API_KEY`) | `bronze.eia_series_raw` |
| `bronze/jobs/noaa_ingest.py` | NOAA daily degree-day files, 2010 to this year | `bronze.noaa_degree_days_raw` |
| `bronze/jobs/kalshi_ingest.py` | Kalshi natural gas events, markets and daily prices (needs `MONGODB_URI`) | MongoDB `bronze`, see `bronze/tables/pm_mongo_collections.md` |
| `bronze/jobs/polymarket_ingest.py` | Polymarket natural gas markets and price histories (needs `MONGODB_URI`) | MongoDB `bronze` |
| `bronze/jobs/stooq_ingest.py` | Front-month futures file in `data/stooq/`, saved by hand from the Stooq page (see `bronze/tables/stooq_file_raw.sql`) | `bronze.stooq_file_raw` |

**Step 2. Clean: bronze to silver, typed, keyed and de-duplicated**

| Run | What it does | Writes |
|-----|--------------|--------|
| `silver/jobs/cftc_clean.py` | Types and keys, hedge-fund net position, the date each report became public | `silver.cftc_cot_weekly` |
| `silver/jobs/eia_clean.py` | Types and keys, one row per day or week, release date of each storage report | `silver.eia_spot_price_daily`, `silver.eia_storage_weekly` |
| `silver/jobs/noaa_clean.py` | Parses the text files into one row per day, location and weighting | `silver.noaa_degree_days_daily` |
| `silver/jobs/pm_clean.py` | Flattens the nested JSON from MongoDB (needs `MONGODB_URI`) | `silver.pm_event`, `silver.pm_market`, `silver.pm_price` |
| `silver/jobs/stooq_clean.py` | Types and checks the futures file | `silver.stooq_ng_futures_daily` |

**Step 3. Shared calendar** (after `cftc_clean` and `eia_clean`)

| Run | What it does | Writes |
|-----|--------------|--------|
| `silver/jobs/calendar_build.py` | One row per week: which storage report, positions report and weather days were public by that Friday's close. Every serving table joins through it, so no week uses data the market could not have seen | `silver.calendar_weekly` |

**Step 4. Serve: silver to gold**

| Run | What it does | Writes |
|-----|--------------|--------|
| `gold/jobs/weekly_natgas_build.py` | One row per week: prices, storage, weather and trader positions, joined through the calendar | `gold.weekly_natgas` |
| `gold/jobs/daily_natgas_build.py` | One row per day: prices and US degree days, for day-by-day event views (after the weekly job) | `gold.daily_natgas` |
| `gold/jobs/pm_build.py` | Prediction-market forecasts next to what happened, and the price each Kalshi ladder implied | `gold.pm_forecast`, `gold.pm_implied_price` |

**Quality.** `quality/<name>_checks.py` holds the checks each job runs. Most can also be run on
their own and only read: `uv run python quality/calendar_checks.py`. `quality/quality_log.md`
lists every issue found, how many records it touched, whether it is critical or recoverable, and
how it was handled.

**Step 5. Analysis** (read-only; nothing is written to the database)

Run with `uv run --with matplotlib python analysis/<file>.py`. Charts are written to
`analysis/figures/`.

| Run | What it answers |
|-----|-----------------|
| `analysis/q1_storage_weather.py` | Question 1: how much of the weekly price change goes with storage surprises and weather |
| `analysis/q2_speculation.py` | Question 2, the numbers: do hedge funds move before or after the price |
| `analysis/q2_chart.py` | Question 2, chart of position changes against price moves at each lag |
| `analysis/q2_event_chart.py` | Question 2, price and fund positions through the January 2026 spike |
| `analysis/q3_cold_snaps.py` | Question 3: prices and fund positions in cold-snap weeks against other winter weeks |
| `analysis/q4_prediction_markets.py` | Question 4: how accurate Kalshi and Polymarket were, and whether they moved before futures |
| `analysis/calendar_release_lags.py` | How old the newest public positions report was each week |

**Project site.** `dashboard/` is the visualization tool: `dashboard/export_snapshot.py` reads
the gold tables (read-only) into one data file, and the pages draw from that file. See
`dashboard/README.md`.

**Tests.** `make test` runs the unit tests in `tests/unit/` (no database needed).
`tests/integration/` holds the tests that need the database.

## Owners

| Area | Owner |
|------|-------|
| CFTC positions (natural gas + WTI), database, architecture, merges | Shanmukh |
| EIA | Grace |
| NOAA + shared calendar | Sravana |
| Kalshi / Polymarket + MongoDB, PM | Rohan |
| WTI price | loaded by the EIA jobs |
