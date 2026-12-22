# Data quality log

One entry per issue found. Severity: **critical** = the job stops; **recoverable** = logged, the
job continues. Automated checks live next to this file (`quality/<source>_checks.py`).

## NOAA degree days (Sravana)

Checks: `quality/noaa_checks.py`, run automatically after every bronze and silver load.
First full load on 2026-11-22 (85 files, 2010-01-01 to 2026-11-20); the 2026 files were reloaded
on 2026-11-24 and 2026-11-29. Results below are from the frozen data (last load 2026-11-29: 85
files, 2010-01-01 to 2026-11-27, 2,774 bronze lines, 37,050 silver rows holding 67,925 values),
re-checked read-only on 2026-12-05 with `uv run python quality/noaa_checks.py`: all checks pass.

| ID | Check / issue | Severity | Result | Handling |
|---|---|---|---|---|
| NOAA-1 | Missing-value codes or sentinels (blank, `M`, `-9999`, values above 150) in the in-scope rows | recoverable | 0 of 67,925 in-scope values (0 across all regions) | Re-checked after every load; any future one becomes NULL in silver and is counted here |
| NOAA-2 | File structure: Product/Regions/Weights + `Region\|` header, every row has one value per date | critical | 85 of 85 files pass | A bad file stops the silver job; silver is left unchanged |
| NOAA-3 | Gas-weighted HDD exists only for the US and the 9 census divisions (no states, no CDD) | recoverable (design) | Confirmed in `UtilityGas.Heating.txt`, 2010-2026 | US gets both gas- and population-weighted HDD; PA/TX/NY/CA and all CDD use population weighting. `weighting` column says which |
| NOAA-4 | Current-year files change daily, so each run reloads them as a new version | recoverable | Re-run with no NOAA change: 0 new lines, 85 files skipped. The 2026-11-24 and 2026-11-29 runs each added a new version of the 5 changed 2026 files (146 lines each): 95 versions of 85 files | Bronze keeps every version (grows by ~146 lines per day of updates); silver reads only the latest version of each file |
| NOAA-5 | Gaps in the daily series; latest day lags the run date | recoverable | 0 missing days in all 11 series; data ends 2026-11-20 on the 2026-11-22 run and 2026-11-27 on the 2026-11-29 run | `noaa_date_gaps` check logs any gap; silver must hold one value per in-scope region x day in bronze (critical, passes: 67,925 = 67,925) |

## EIA prices and storage

Checks: `quality/eia_checks.py`, run automatically after every bronze and silver load. The ingest
job also stops if the records fetched for a series do not equal the total the API reports for it.
Results below are from the first full load on 2026-11-23 (18,685 records: Henry Hub spot 7,508
days, 1997-01-07 to 2026-11-17; WTI spot 10,296 days, 1986-01-02 to 2026-11-17; Lower 48 storage
881 weeks, 2010-01-01 to 2026-11-13).

| ID | Check / issue | Severity | Result | Handling |
|---|---|---|---|---|
| EIA-1 | Types: the API sends every period and value as text | critical if unreadable | 18,684 of 18,684 published values are numbers; 0 periods that are not a `YYYY-MM-DD` date | Bronze keeps the text; silver stores DATE and NUMERIC. A value or period that cannot be read stops the silver job |
| EIA-2 | Missing values: a day published without a price | recoverable | 1 of 7,508 Henry Hub days (2018-01-05); 0 WTI days; 0 storage weeks | Row kept with a NULL price; never filled in or interpolated |
| EIA-3 | Negative price | recoverable | 1 WTI day: -36.98 on 2020-04-20 | Real (the day the May 2020 futures contract went negative); kept as published. Silver only requires natural gas to be above zero |
| EIA-4 | Extreme daily moves (more than 50% from the previous day) | recoverable | Henry Hub 16 days in 8 episodes: Feb 2003, Jan 2018, Oct 2020, Feb 2021 (3.76 to 23.86 in four trading days), Jan 2024, Nov 2024, Jan 2025, Jan to Feb 2026 (all-time high 30.72 on 2026-01-23). WTI 2 days (2020-04-20, 2020-04-22) | Kept as published: these are the events the project studies. The days are listed after every load so a bad feed value would stand out |
| EIA-5 | Daily series have no rows for weekends, holidays and market closures | recoverable | 0 weekend rows. Henry Hub: 283 weekdays without a row in 30 years (140 of them from 2010 on); one gap longer than 5 days, 2005-09-22 to 2005-10-07 (15 days, after Hurricane Rita). WTI: 368 weekdays without a row in 41 years (163 from 2010 on), no gap longer than 5 days | No rows are invented; joins use the trading days that exist. `eia_daily_gaps` logs the counts and where the last long gap ends |
| EIA-6 | Storage weeks: weekday and spacing | recoverable | 881 weeks, all ending on a Friday, all 7 days apart, 0 missing weeks | Logged after every load; a week that does not end on a Friday is kept and counted |
| EIA-7 | Storage release date is not in the feed, and EIA moves the report in holiday weeks | recoverable (design) | Only the week-ending date is published. EIA's holiday release schedule (the live page plus archived copies back to 2010) lists 50 of the 881 weeks: 27 published a day early, on Wednesday, and 23 published after the normal Thursday (22 on Friday; the week ending 2025-12-19 on Monday 2025-12-29, four days late). The Thursday rule alone was early for those 23 weeks | `release_date_est` is the first Thursday after the week ends (`release_date_basis = weekly_schedule`, 831 weeks) except for the holiday weeks, which take EIA's scheduled date from `silver/reference/eia_storage_release_overrides.csv`, one EIA source per row (`eia_schedule`, 50 weeks). These are EIA's published schedules, not confirmed timestamps, and the schedule lists planned holiday shifts only: an unplanned delay (a weather closure, a shutdown) would not be on it. The `eia_release_basis` check logs the counts after every load |
| EIA-8 | Duplicates and revised records | recoverable | 0 records sharing a series and period. Re-run with no EIA change: 0 records loaded, 18,685 skipped | Each record is hashed; an unchanged one is skipped, a revised one is appended as a new version and silver reads only the latest |
| EIA-9 | Three series, three units | critical | `$/MMBTU` (Henry Hub), `$/BBL` (WTI), `BCF` (storage), one unit per series in every record | The unit is checked per series; a different unit stops the job, because it would mean the number changed meaning |
| EIA-10 | The series lag the run date | recoverable | On the 2026-11-23 run: prices end 2026-11-17 (6 days old), storage ends 2026-11-13 (10 days old) | `eia_freshness` logs the last period per series and warns when one is more than 14 days old |
| EIA-11 | Silver matches bronze | critical | 17,804 price rows = 17,804 bronze records; 881 storage rows = 881; 1 NULL = 1 missing value; 0 silver rows without a bronze record | The silver job exits 1 if these differ |

## EIA prices and storage

Checks: `quality/eia_checks.py`, run automatically after every bronze and silver load. The ingest
job also stops if the records fetched for a series do not equal the total the API reports for it.
Results below are from the first full load on 2026-11-23 (18,685 records: Henry Hub spot 7,508
days, 1997-01-07 to 2026-11-17; WTI spot 10,296 days, 1986-01-02 to 2026-11-17; Lower 48 storage
881 weeks, 2010-01-01 to 2026-11-13).

| ID | Check / issue | Severity | Result | Handling |
|---|---|---|---|---|
| EIA-1 | Types: the API sends every period and value as text | critical if unreadable | 18,684 of 18,684 published values are numbers; 0 periods that are not a `YYYY-MM-DD` date | Bronze keeps the text; silver stores DATE and NUMERIC. A value or period that cannot be read stops the silver job |
| EIA-2 | Missing values: a day published without a price | recoverable | 1 of 7,508 Henry Hub days (2018-01-05); 0 WTI days; 0 storage weeks | Row kept with a NULL price; never filled in or interpolated |
| EIA-3 | Negative price | recoverable | 1 WTI day: -36.98 on 2020-04-20 | Real (the day the May 2020 futures contract went negative); kept as published. Silver only requires natural gas to be above zero |
| EIA-4 | Extreme daily moves (more than 50% from the previous day) | recoverable | Henry Hub 16 days in 8 episodes: Feb 2003, Jan 2018, Oct 2020, Feb 2021 (3.76 to 23.86 in four trading days), Jan 2024, Nov 2024, Jan 2025, Jan to Feb 2026 (all-time high 30.72 on 2026-01-23). WTI 2 days (2020-04-20, 2020-04-22) | Kept as published: these are the events the project studies. The days are listed after every load so a bad feed value would stand out |
| EIA-5 | Daily series have no rows for weekends, holidays and market closures | recoverable | 0 weekend rows. Henry Hub: 283 weekdays without a row in 30 years (140 of them from 2010 on); one gap longer than 5 days, 2005-09-22 to 2005-10-07 (15 days, after Hurricane Rita). WTI: 368 weekdays without a row in 41 years (163 from 2010 on), no gap longer than 5 days | No rows are invented; joins use the trading days that exist. `eia_daily_gaps` logs the counts and where the last long gap ends |
| EIA-6 | Storage weeks: weekday and spacing | recoverable | 881 weeks, all ending on a Friday, all 7 days apart, 0 missing weeks | Logged after every load; a week that does not end on a Friday is kept and counted |
| EIA-7 | Storage release date is not in the feed, and EIA moves the report in holiday weeks | recoverable (design) | Only the week-ending date is published. EIA's holiday release schedule (the live page plus archived copies back to 2010) lists 50 of the 881 weeks: 27 published a day early, on Wednesday, and 23 published after the normal Thursday (22 on Friday; the week ending 2025-12-19 on Monday 2025-12-29, four days late). The Thursday rule alone was early for those 23 weeks | `release_date_est` is the first Thursday after the week ends (`release_date_basis = weekly_schedule`, 831 weeks) except for the holiday weeks, which take EIA's scheduled date from `silver/reference/eia_storage_release_overrides.csv`, one EIA source per row (`eia_schedule`, 50 weeks). These are EIA's published schedules, not confirmed timestamps, and the schedule lists planned holiday shifts only: an unplanned delay (a weather closure, a shutdown) would not be on it. The `eia_release_basis` check logs the counts after every load |
| EIA-8 | Duplicates and revised records | recoverable | 0 records sharing a series and period. Re-run with no EIA change: 0 records loaded, 18,685 skipped | Each record is hashed; an unchanged one is skipped, a revised one is appended as a new version and silver reads only the latest |
| EIA-9 | Three series, three units | critical | `$/MMBTU` (Henry Hub), `$/BBL` (WTI), `BCF` (storage), one unit per series in every record | The unit is checked per series; a different unit stops the job, because it would mean the number changed meaning |
| EIA-10 | The series lag the run date | recoverable | On the 2026-11-23 run: prices end 2026-11-17 (6 days old), storage ends 2026-11-13 (10 days old) | `eia_freshness` logs the last period per series and warns when one is more than 14 days old |
| EIA-11 | Silver matches bronze | critical | 17,804 price rows = 17,804 bronze records; 881 storage rows = 881; 1 NULL = 1 missing value; 0 silver rows without a bronze record | The silver job exits 1 if these differ |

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

## Shared weekly calendar (Sravana)

Checks: `quality/calendar_checks.py`, run automatically after `silver/jobs/calendar_build.py`.
First load into the shared database on 2026-11-29 (run by Shanmukh after refreshing EIA, CFTC
and NOAA): 884 weeks, including the unfinished week 2026-12-04. The fixed job, which ends at the
last finished week, was re-run the same day and removed that row. Results below are from the
frozen data (883 weeks, 2010-01-01 to 2026-11-27), re-checked read-only on 2026-12-05 with
`uv run python quality/calendar_checks.py`: all three critical checks pass.

| ID | Check / issue | Severity | Result | Handling |
|---|---|---|---|---|
| CAL-1 | Look-ahead: a week must only "know" data released by its close (Fri 2:30 PM ET) | critical | 0 weeks know a storage week released after the close or a CFTC report released at or after it | EIA storage (10:30 AM) counts on its release day; CFTC (3:30 PM Friday) only from the next day, so a week normally knows the previous Tuesday's report, not its own |
| CAL-2 | Weeks are contiguous Saturday..Friday weeks from 2010-01-01 | critical | 883 weeks, all Fridays, 0 gaps | A gap or non-Friday week stops the job; the table also has CHECK constraints |
| CAL-3 | Known CFTC report is older than usual | recoverable | 848 weeks at 10 days; 35 longer: 5 holiday weeks at 11 days, the 2013 shutdown (5 weeks, up to 31 days), the 2018-19 shutdown (9 weeks, up to 45), the 2023 outage (5 weeks, up to 31) and the 2025 shutdown (11 weeks, up to 52 days on 2025-11-14 and 2025-11-21). In 17 of these weeks no new report became public at all | Kept: during a shutdown the newest public report really was weeks old. Gold joins on `known_cftc_report`, never on the report of the same week |
| CAL-4 | Known storage week is older than usual | recoverable | 881 weeks at 7 days; 1 at 14 days: 2025-12-26 (EIA published the 2025-12-19 week on Mon 2025-12-29) | Kept as the schedule says; the `calendar_known_lag` check lists these after every load |
| CAL-5 | NOAA weather has no release date in the data | recoverable (design) | Live 2026 files checked 2026-11-29: last modified 08:07 UTC (~3 AM ET) with data through 2026-11-27 | `weather_release_date_est` = week_ending + 2 and `known_weather_through` = week_ending - 2. One observation of the lag, so it is an estimate; matches NOAA-5 (data ending 2 days before the run) |
| CAL-6 | Coverage: weeks with no storage week, CFTC report or price day loaded | recoverable | 1 week without storage and 1 without a CFTC report (both 2026-11-27, the latest week, whose reports were not out yet on 2026-11-29); 0 without a price day. The unfinished week 2026-12-04 from the first load was removed | Kept with NULLs, never filled in; the next run fills them once the sources publish |

## Weekly serving table `gold.weekly_natgas` (Shanmukh)

Checks: `quality/weekly_natgas_checks.py`, run inside `gold/jobs/weekly_natgas_build.py` before it
commits; a failed critical check rolls the whole load back. Results below are from the first load on
2026-11-29, after refreshing EIA, CFTC and NOAA and building the calendar: 882 weeks, 2010-01-01 to
2026-11-20, 52 columns.

| ID | Check / issue | Severity | Result | Handling |
|---|---|---|---|---|
| GOLD-1 | Look-ahead or stale joins: a row must hold the newest storage report and CFTC report released by its Friday close, not a later one and not an older one | critical | 0 rows with a storage week, CFTC report or weather day from after the close; 0 rows older than what was public | Every source joins through the calendar's `known_*` columns. The check works out "newest released by the close" again from the silver release dates, so a calendar built before a source refresh is caught too |
| GOLD-2 | Errors in the SQL transform (wrong join, wrong week, wrong average) | critical | 882 rows x 52 columns recomputed in Python from the silver tables: 0 values differ | `expected_rows` is a second implementation of the table; any difference stops the job. Unit tests cover it with hand-checkable data |
| GOLD-3 | One row per finished week | critical | 882 rows = 882 finished calendar weeks, 0 gaps | A week is written only when prices are loaded through its Friday, so the "close" is never a mid-week price. The week of 2026-11-27 waits for prices (loaded to 2026-11-24) |
| GOLD-4 | 5-year averages need five earlier years; storage and weather start in 2010 | recoverable (design) | Storage surprise and degree-day anomalies are blank for 263 weeks (2010-01-01 to 2015-01-09) and filled for 619; 0 missing from 2015-02 on (616 weeks) | Left NULL rather than averaged over fewer years. Analyses that use these columns start in 2015 |
| GOLD-5 | Weeks with no new report | recoverable | Storage: 1 week (2025-12-26; EIA published the 2025-12-19 week on Mon 2025-12-29). CFTC: 17 weeks (3 in Oct 2013, 5 in Jan-Feb 2019, 3 in Feb 2023, 6 in Oct-Nov 2025: shutdowns and the 2023 outage) | The row keeps the newest public report and `storage_new_report` / `cftc_new_report` is FALSE, so an analysis can count each report once |
| GOLD-6 | Extreme weekly price moves | recoverable | 11 weeks with a Henry Hub log return beyond +/-0.4 (about +49% or -33%): 2020-10-09, 2021-02-12, 2021-02-26, 2022-12-30, 2024-01-12, 2024-01-19, 2025-01-17, 2025-01-24, 2026-01-23, 2026-01-30, 2026-02-06 | Kept as published (real cold-snap prices). Listed after every load so analyses report results with and without them |
| GOLD-7 | A Friday-to-Friday change hides spikes inside the week | recoverable (design) | Week of 2021-02-19: high 23.86, close 4.96. Week of 2026-01-30: high 25.01, close 7.18 | `hh_week_high` and `hh_week_low` hold the highest and lowest daily price of each week |
| GOLD-8 | Storage released on a Friday morning is counted as public at that Friday's close, but the price is the EIA daily spot price, not a 2:30 PM settle | recoverable (design) | 22 weeks have a storage release on the week's Friday (holiday schedule) | Kept. Noted as a limit for those weeks until a settle price is loaded |
| GOLD-9 | A zero or negative price has no percent change | recoverable | WTI was -36.98 on Mon 2020-04-20, but no Friday close is zero or negative: 0 weeks affected | Rule in place: WTI change columns are NULL when either week's price is not above zero |

## Daily serving table `gold.daily_natgas` (Shanmukh)

One row per calendar day: Henry Hub and WTI spot price and US degree days of that day, for
day-by-day event views (the weekly table keeps one Friday close per week). Checks:
`quality/daily_natgas_checks.py`, run inside `gold/jobs/daily_natgas_build.py` before it commits;
a failed critical check rolls the whole load back. Results below are from a build on a local copy
of the shared silver tables on 2026-11-30, run twice with the same result: 6,175 days, 2010-01-01
to 2026-11-27, 5 columns.

| ID | Check / issue | Severity | Result | Handling |
|---|---|---|---|---|
| DAY-1 | One row per calendar day, no gaps and no repeats | critical | 6,175 rows = 6,175 days from 2010-01-01 to 2026-11-27 | Days come from a generated series, not from the sources, so a day with no price and no weather still has a row. Also the primary key |
| DAY-2 | Errors in the SQL transform (wrong join, wrong weighting, wrong commodity) | critical | 6,175 rows x 5 columns recomputed in Python from the silver tables: 0 values differ | `expected_rows` is a second implementation of the table; any difference stops the job. Unit tests cover it with hand-checkable data |
| DAY-3 | The two serving tables must agree: the highest and lowest daily price inside each week must equal `gold.weekly_natgas.hh_week_high` and `hh_week_low` | recoverable | 881 weeks compared, 0 different. The week ending 2010-01-01 starts on 2009-12-26, before this table does, and is left out | A difference means the two tables were built from different loads; rebuild the older one |
| DAY-4 | Weekdays without a Henry Hub price | recoverable | 141 of 4,408 weekdays up to 2026-11-24 (holidays, and days EIA published without a value); 0 prices on a weekend | Left NULL, never filled or carried forward. A chart draws the priced days only |
| DAY-5 | The newest rows have weather but no price yet | recoverable | Price loaded to 2026-11-24, weather to 2026-11-27: 3 rows with degree days only | Kept with NULL prices; the next run fills them once EIA publishes |
| DAY-6 | A row is keyed by the day a value describes, not the day it became public (prices come out the next business day, degree days about two days later, see CAL-5) | recoverable (design) | All 6,175 rows | For looking back at an event only. Anything that must use only what the market could see uses `gold.weekly_natgas`, which joins through the calendar's `known_*` columns |

## Prediction-market gold tables (Rohan)

`gold.pm_forecast` (each resolved market's probability 1, 3, 7 and 14 days before close, next to
the result) and `gold.pm_implied_price` (the month-end price implied by each Kalshi strike
ladder, per day), built in SQL by `gold/jobs/pm_build.py`. Tested in a fresh `scratch_rohan_v6`
on 2026-11-30, run twice with the same counts: 2,888 forecast rows, 231 Kalshi ladder days
(before PM-25 and PM-26: 3,012 and 232).

| ID | Check / issue | Severity | Result | Handling |
|---|---|---|---|---|
| PM-17 | A market priced before its last day must get a 1-day forecast row (catches a broken join in the SQL) | critical | 0 missing | Job stops and the transaction rolls back; gold unchanged |
| PM-18 | Resolved markets with no forecast row | recoverable | 38 with no daily prices at all (PM-4); 26 with no usable price before the day they actually closed (was 23 before PM-25/26) | Left out: there is no forecast to score |
| PM-19 | Forecast taken from an old price (no trade or quote near the horizon) | recoverable | 226 of 2,888 rows more than 2 days stale (was 306 of 3,012) | `days_stale` column; accuracy figures use rows with `days_stale <= 2` |
| PM-20 | Forecast taken from a market's first price (Polymarket histories often open at a 0.50 placeholder) | recoverable | 546 of 2,888 rows (was 612 of 3,012) | `first_point` column; accuracy figures exclude them, together with untraded markets |
| PM-21 | The Kalshi ladder must cross 0.50 exactly once for a median: count the strikes where P(above) drops from >= 0.50 to < 0.50 | recoverable | After PM-25: 231 ladder days, 217 cross once, 11 twice, 1 five times, 2 never. Before PM-25: 232 days, 209 once, 23 more than once (16 twice, 5 three times, 2 five times). The first build kept the lowest crossing, which put 9 April days (Apr 1, 8, 18-24) at $1.10-1.15 while futures were near $2.60 | `n_crossings` column; `implied_median` and `implied_error` NULL unless it is 1 (also a table CHECK); `pm_gold_ladder_crossings` reports the days |
| PM-22 | Kalshi settled result must equal (settlement price > strike): catches a mis-parsed strike or result | critical | `silver.pm_market.settlement_value` (Kalshi `expiration_value`, blank in `/events` for some settled markets, so read from `/historical`): 290 of 290 settled markets have a value, 0 disagree with their result | Job exits 1 if any disagree |
| PM-23 | Settlement value missing, or markets of one event disagree on it | recoverable | 0 missing, 0 events with several values (7 settled months, Nov open) | Logged; `gold.pm_implied_price.implied_error` is NULL without it |
| PM-24 | Empty-book Kalshi midpoints sit near 0.50 on far strikes and fake extra crossings | recoverable | 614 of 7,887 Kalshi price rows are bid/ask midpoints between 0.45 and 0.55. A filter on the ladder's ends (lowest strike >= 0.50, highest < 0.50) does not catch them: all 9 bad April days pass it | Handled by PM-21 (exactly one crossing) and PM-25 (empty books left out) |
| PM-25 | Kalshi midpoint from an empty order book (bid about 0.01, ask about 0.99): a 0.50 that is not a forecast | recoverable | Spreads of the 6,370 midpoint days are bimodal: median 0.06, 75% <= 0.10, and a cluster above 0.80 that is almost all near 0.50 (565 of 568). 611 have a spread above 0.50, 570 of them between 0.45 and 0.55 | `silver.pm_price.bid_ask_spread` (midpoints only; silver row counts unchanged); gold leaves out midpoints with a spread above 0.50; check `pm_empty_book_midpoints`. Effect (traded, not stale, not first point): Kalshi Brier at 3 days 0.053 -> 0.029, at 7 days 0.069 -> 0.040; ladder days with a median 209 -> 217; 1 ladder day had only empty books (232 -> 231) |
| PM-26 | Polymarket touch markets resolve as soon as the level is hit, often days before their scheduled end, so a horizon counted from the scheduled end scored forecasts made after the answer was known | recoverable | Bronze has Polymarket's `closedTime`: 137 of 790 closed Polymarket markets closed more than a day early; 79 of 120 touch markets that resolved Yes closed more than 2 days early, none that resolved No. Before the fix 46 of 589 one-day touch rows were scored on or after the actual close | `silver.pm_market.closed_time`; `gold.pm_forecast.close_date` = earlier of the schedule and `closed_time` (`scheduled_close_date`, `closed_early` kept); check `pm_gold_closed_early` (120 of 1,015 markets). Forecast rows 3,012 -> 2,888. Polymarket Brier at 1 day 0.068 (base rate 0.078) -> 0.082 (base rate 0.152): scored fairly, Polymarket clearly beats the base rate |

## Front-month natural gas futures (Rohan)

Source in use: **Stooq NG.F** (continuous front-month NYMEX Henry Hub futures), daily table at
https://stooq.com/q/d/?s=ng.f . Stooq's CSV download link is not offered there, so the table
shown on the page (pages 1-7) was read in a browser on 2026-11-29 and saved unchanged as
`data/stooq/ng_f_daily_2025-12_2026-11.csv` (shared Drive): 251 trading days, 2025-12-01 to
2026-11-27; the saved file matches the page's own row sums exactly (open 791.676, high 812.562,
low 770.519, close 790.722). `bronze/jobs/stooq_ingest.py` -> `bronze.stooq_file_raw` (one row
per file line) -> `silver/jobs/stooq_clean.py` -> `silver.stooq_ng_futures_daily`.
Needed because Kalshi and Polymarket settle on the front-month futures price, not Henry Hub
spot; EIA's futures series (RNGC1) ends in April 2024.
Yahoo Finance was tried first and dropped (FUT-1).

| ID | Check / issue | Severity | Result | Handling |
|---|---|---|---|---|
| FUT-1 | Yahoo Finance chart API refused every request (HTTP 429) on 2026-11-29, including a retry an hour later; it is unofficial and undocumented | recoverable (design) | 0 responses stored | Dropped; Stooq is the source |
| FUT-2 | Stooq offers no download: data read from the page table, not an API or file | recoverable (design) | 251 rows; saved file matches the page's row sums exactly | File kept in the Drive with this note; bronze keeps every line as saved |
| FUT-3 | File header, field count, date format, numeric prices, missing close | critical | 251 of 251 lines parse | Job stops on the first bad line, silver unchanged |
| FUT-4 | Two rows on one date | critical | 0 | Job stops; also the primary key |
| FUT-5 | Zero or negative price, or high below low | critical | 0 | Job stops; also table CHECK constraints |
| FUT-9 | 2026-11-26 is Thanksgiving: CME energy trades an abbreviated Globex session with no settlement that day, and its trades count toward Friday's trade date. Stooq still shows a bar (open 3.675, equal to Nov 27's open) | recoverable | 1 row; checked against the Stooq page, it is as published | Kept as published in bronze and silver; analysis should not treat it as a settlement day |
| FUT-6 | Gaps of more than 5 calendar days between trading days | recoverable | 0 | Logged by `ng_futures_gaps` |
| FUT-7 | NG.F is the nearest contract, which is not the contract a month-end Kalshi event settles on for most of the month: NG futures expire on the third-last business day of the month before delivery, so on the last day of month M the front month is already M+2's contract. Stooq switches one or two trading days before expiry (steps on 2026-04-27, 05-26, 09-24, 10-26) | recoverable (design) | With 6+ days to close, implied median minus futures close averages +0.24 (May), +0.28 (Oct), +0.35 (Nov); in the last 3 days of each settled month it is within 0.02. On the 25 days flagged `settling_contract` (from expiry on) the mean gap is 0.021 | `gold.pm_implied_price.expiry_date` (third-last CME business day, holidays listed in the build SQL), `settling_contract`, `roll_window` (5th- to 3rd-last business day). Compare levels only on `settling_contract` days; lead-lag uses daily changes with roll-window days left out: same-day correlation 0.75, next day -0.12 (110 day pairs) |
| FUT-8 | Stooq's daily close vs Kalshi's 5 PM ET settlement price: do futures reproduce Kalshi's results better than Henry Hub spot? | recoverable | Futures reproduce 290 of 290 Kalshi results (100%); spot 281 of 290 (96.9%); mean gap to Kalshi's published settlement value $0.017. The 290 markets share only 7 settlement prices (one per settled month), so this is 7 independent comparisons | Check `ng_futures_kalshi_settlement` reports both after every load |
