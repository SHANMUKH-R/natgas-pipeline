# Data quality log

One entry per issue found. Severity: **critical** = the job stops; **recoverable** = logged, the
job continues. Automated checks live next to this file (`quality/<source>_checks.py`).

## NOAA degree days (Sravana)

Checks: `quality/noaa_checks.py`, run automatically after every bronze and silver load.
Results below are from the first full load on 2026-11-22 (85 files, 2010-01-01 to 2026-11-20).

| ID | Check / issue | Severity | Result | Handling |
|---|---|---|---|---|
| NOAA-1 | Missing-value codes or sentinels (blank, `M`, `-9999`, values above 150) in the in-scope rows | recoverable | 0 of 67,848 in-scope values (0 across all regions) | Re-checked after every load; any future one becomes NULL in silver and is counted here |
| NOAA-2 | File structure: Product/Regions/Weights + `Region\|` header, every row has one value per date | critical | 85 of 85 files pass | A bad file stops the silver job; silver is left unchanged |
| NOAA-3 | Gas-weighted HDD exists only for the US and the 9 census divisions (no states, no CDD) | recoverable (design) | Confirmed in `UtilityGas.Heating.txt`, 2010-2026 | US gets both gas- and population-weighted HDD; PA/TX/NY/CA and all CDD use population weighting. `weighting` column says which |
| NOAA-4 | Current-year files change daily, so each run reloads them as a new version | recoverable | Re-run with no NOAA change: 0 new lines, 85 files skipped | Bronze keeps every version (grows by ~146 lines per day of updates); silver reads only the latest version of each file |
| NOAA-5 | Gaps in the daily series; latest day lags the run date | recoverable | 0 missing days in all 11 series; data ends 2026-11-20 on a 2026-11-22 run | `noaa_date_gaps` check logs any gap; silver row count must equal regions x days in bronze (critical, passes: 67,848 = 67,848) |

## CFTC trader positions (Shanmukh)

Checks: `quality/cftc_checks.py`, run automatically after every bronze and silver load. The ingest
job also stops if the records fetched do not equal the count the API reports for the same filter.
Results below are from the first full load into the shared database on 2026-11-22: 2,134 records
= 1,067 weekly reports (2006-06-13 to 2026-11-17) x 2 contracts (natural gas `023651`, WTI crude
`067651`), 194 fields each. Bronze 2,134 rows, silver 2,134 rows.

| ID | Check / issue | Severity | Result | Handling |
|---|---|---|---|---|
| CFTC-1 | Extract is complete: fetched = API count, every record has an id, a contract code we load and a report date, no two share a contract + date | critical | 2,134 fetched = 2,134 reported; 0 without id, 0 unknown codes, 0 bad dates, 0 duplicates | The job stops and loads nothing if any of these fail |
| CFTC-2 | Types: every value arrives as text, numbers included, and the date as `2026-11-17T00:00:00.000` | critical for the 14 position fields | 29,876 position values, 0 missing or not whole numbers | Bronze keeps the text; silver casts to `INTEGER` / `DATE`. A position that will not cast stops the silver job, silver left unchanged |
| CFTC-3 | Missing values: fields the API leaves out of a record | recoverable | 32 cells in 2 records (the first report of each contract, 2006-06-13): the 16 change-from-last-week fields, which have no previous week | NULL in bronze and silver (6 NULLs across the 3 change columns silver keeps); row kept |
| CFTC-4 | Stray spaces in text values | recoverable | 442 values, all in `cftc_commodity_code` (`'023 '` instead of `'023'`, recent records) | Bronze keeps them; silver trims the text it uses and takes the contract from `cftc_contract_market_code` |
| CFTC-5 | Labels change over time while the code stays the same | recoverable | Both contracts renamed from 2022-02-08 (`NATURAL GAS` -> `NAT GAS NYME`, `CRUDE OIL, LIGHT SWEET` -> `WTI-PHYSICAL`); natural gas also has 2 spellings of the contract unit | Silver labels rows from the code (`natural_gas`, `wti_crude`) and keeps the published name in `market_name`. Never filter on the name |
| CFTC-6 | Report date is not always a Tuesday | recoverable | 28 of 2,134 reports (14 holiday weeks x 2 contracts: 13 Mondays, 1 Wednesday) | Row kept with its real date; `release_date_est` is still the Friday of that week unless CFTC rescheduled the report (CFTC-11) |
| CFTC-7 | Weekly spacing and missing weeks | recoverable | 44 steps are 6 or 8 days (the holiday weeks above); 0 missing weeks in 20 years | Logged after every load; a step over 8 days would show up as `missing_weeks` |
| CFTC-8 | Duplicates and revised records | recoverable | 0 duplicates. Re-run with no CFTC change: 0 records loaded, 2,134 skipped | Each record is hashed; an unchanged one is skipped, a revised one is appended as a new version and silver reads only the latest |
| CFTC-9 | Internal consistency: each side's categories must add up to open interest | recoverable | 0 of 2,134 records off, on both the long and the short side | Logged after every load; a mismatch would be reported, row kept |
| CFTC-10 | Crop-year split columns (`_old`, `_other`) | recoverable (design) | 0 of 2,134 records where any of the 34 `_old` fields differs from its `_all` twin; `open_interest_other` is 0 in every record | They only matter for agricultural contracts, so silver leaves them out; they stay in bronze |
| CFTC-11 | Release date is not in the feed, and CFTC published some reports weeks late | recoverable (design) | Only the as-of date is published. 37 of the 1,067 weekly reports (74 rows) were not published on the normal Friday: government shutdowns in Oct 2013 (5 reports), Dec 2018 to Feb 2019 (10) and Oct to Dec 2025 (12), the Feb to Mar 2023 reporting outage (7), and 3 one-off shifts (an office closure in Jan 2025, two holiday weeks in Dec 2025). The Friday rule was up to 50 days early for these | `release_date_est` is the Friday of the report week (`release_date_basis = weekly_schedule`, 2,060 rows) except for the late weeks, which take the date in `silver/reference/cftc_release_overrides.csv`, one CFTC notice per row: `cftc_notice` where CFTC stated the date (48 rows), `cftc_notice_derived` where it stated only a catch-up pattern (26 rows, set so they are never early). These are CFTC's published schedules, not confirmed timestamps. The `cftc_release_basis` check logs the counts after every load. Ordinary holiday weeks still use the Friday rule and can be 1 to 3 days early (13 estimated Fridays fall on a fixed-date federal holiday) |
| CFTC-12 | Silver matches bronze | critical | 2,134 silver rows = 2,134 bronze records; 0 silver rows without a bronze record | The silver job exits 1 if these differ |

## Kalshi / Polymarket prediction markets (Rohan)

Bronze = MongoDB Atlas, team project `natgas-team5`, database `bronze` (collections in
`bronze/tables/pm_mongo_collections.md`). Ingest jobs: `bronze/jobs/kalshi_ingest.py`,
`bronze/jobs/polymarket_ingest.py`. Results below are from the first full load into the team
cluster on 2026-11-23: Kalshi 8 events / 330 markets / 7,597 daily candles (2026-04-02 to
2026-11-23); Polymarket 198 natural gas events / 808 markets / 5,891 daily price points
(2026-03-25 to 2026-11-23). Silver-stage issues are added with `silver/jobs/pm_clean.py`.

| ID | Check / issue | Severity | Result | Handling |
|---|---|---|---|---|
| PM-1 | Request fails, is not JSON, or lacks the field we read (`events`, `markets`, `candlesticks`, `history`) | critical | 0 failures; every call HTTP 200 | The job stops and stores nothing |
| PM-2 | Kalshi settled events come back with no nested markets | recoverable | 5 of 8 events (Apr-Aug 2026), 200 of 330 markets | Their markets and candles are fetched from the `/historical` endpoints; logged as `kalshi_event_without_nested_markets` |
| PM-3 | Polymarket `clobTokenIds` arrives as a JSON list written as text | critical if not parseable | 808 of 808 parse | Parsed to get the "Yes" token; unparseable text stops the job |
| PM-4 | Empty Polymarket daily price histories: closed markets with real trading (e.g. "hit (LOW) $2.60 Week of April 13 2026", about $3.8k volume) where `interval=max&fidelity=1440` returns no points, while `startTs`/`endTs` with `fidelity=60` returns hourly points | recoverable | 38 of 808 markets | Stored as returned and logged as `polymarket_empty_price_history`; an hourly fallback fetch (`startTs`/`endTs`, `fidelity=60`) is planned for Milestone 3 |
| PM-5 | Open markets change every day (new candle / price point, live prices inside the events page) and their URLs contain "now" | recoverable | 40 open Kalshi markets; re-run right after the first load: Kalshi events 1 stored / historical 0 stored, 5 unchanged / candles 0 stored, 330 unchanged; Polymarket search 3 stored, 2 unchanged / prices 18 stored, 790 unchanged (the stored ones are pages and open markets whose live prices or newest point changed between the runs) | Versions are keyed by endpoint + market, not URL; a changed response is a new version, unchanged ones are skipped; nothing deleted |
| PM-6 | Search pages may repeat events or include non-natural-gas events | recoverable | 0 repeats, 0 off-topic | Pages stored whole; the ingest keeps the first copy of a repeated event; silver filters and de-duplicates |

Silver (`silver/jobs/pm_clean.py`, checks `quality/pm_checks.py`). Results below are from the
load into `silver` on 2026-11-23 after the settlement-day re-ingest (PM-16), tested first in a
fresh scratch schema with the same counts: 206 events, 1,138 markets, 13,778 daily prices.

| ID | Check / issue | Severity | Result | Handling |
|---|---|---|---|---|
| PM-7 | Silver matches what the job built; every market has its event, every price its market | critical | 206 / 1,138 / 13,778 rows as built; 0 orphans | The job exits 1 if these differ |
| PM-8 | Polymarket threshold and HIGH/LOW exist only in the question text; outcome lists arrive as JSON text | critical if unreadable | 649 of 649 touch markets parsed; all lists parse | Regex `hit (HIGH|LOW) $X`; an unparseable question or list stops the job |
| PM-9 | Three different bet rules: Polymarket touch, Kalshi close above, Polymarket daily Up/Down (no threshold) | recoverable (design) | close_above 330, touch 649, up_down 159 | `rule_type` column; never compare across rules without it. Markets settle on front-month futures, not Henry Hub spot |
| PM-10 | Live and historical Kalshi candles name the price field differently (`close_dollars` vs `close`) | recoverable | 200 historical markets | Parser reads either name |
| PM-11 | Kalshi days with quotes but no trade | recoverable | 6,370 of 7,887 Kalshi days (80.8%); 77 of 330 Kalshi markets never traded | Priced at the bid/ask midpoint, `price_source = bid_ask_mid`; analysis can filter |
| PM-12 | Polymarket histories start at exactly 0.50 (default before trading) | recoverable | 322 of 770 histories | Kept as published; exclude the first 0.50 point in analysis |
| PM-13 | Empty Polymarket daily histories (PM-4); closed market without a clean 0/1 result | recoverable | 38 markets without prices; 1 closed market unresolved | No price rows until the Milestone 3 hourly fallback; `resolved_yes` NULL rather than guessed |
| PM-14 | Last daily probability points the other way to the result | recoverable | Kalshi 0 of 234 (3 before PM-16); Polymarket 81 of 751 | Polymarket: mostly the final move came after the day's snapshot; noted as a limit of daily data |
| PM-15 | Time zones and day boundaries: API times in UTC, rules in Eastern time; a Kalshi candle's `end_period_ts` is midnight ET at the end of its day | recoverable | all prices | `price_date` is the Eastern-time date (`end_period_ts - 1` for Kalshi); several points on one day keep the last |
| PM-16 | Kalshi settlement-day candle missing: the request ended at the 5 PM close, but the last daily candle ends at midnight ET after it; dates were also one day late | recoverable (fixed) | candles 7,597 -> 7,887 after re-ingest (290 settled markets +1 each, 40 open unchanged); first price on the opening day and last on settlement day for 290 of 290 settled markets | `candle_url` asks for one extra day; re-ingested 2026-11-23 (new versions, nothing deleted); silver uses `end_period_ts - 1` |
