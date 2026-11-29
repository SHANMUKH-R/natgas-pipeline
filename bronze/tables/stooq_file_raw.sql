-- bronze.stooq_file_raw
-- Owner: Rohan. Written by bronze/jobs/stooq_ingest.py.
-- Source: Stooq, NG.F (continuous front-month NYMEX Henry Hub natural gas futures), daily
-- historical-data page https://stooq.com/q/d/?s=ng.f . Stooq's CSV download link is not
-- offered on that page (checked 2026-11-29), so the table shown on the page (40 rows per page,
-- pages l=1..7) was read in a browser on 2026-11-29 and saved, unchanged, as
-- data/stooq/ng_f_daily_2025-12_2026-11.csv (date, open, high, low, close; Stooq shows volume
-- and open interest as 0 for this series, so they were not kept). The file is in the shared
-- Drive folder. Extract scope (documented): 2025-12-01 to 2026-11-27, the prediction-market
-- period plus one month before it.
-- Why: Kalshi and Polymarket settle on the front-month futures price, not Henry Hub spot;
-- EIA's futures series (RNGC1) ends in April 2024 and Yahoo Finance refused our requests.
--
-- As published: one row per file line, the line exactly as in the file (header included).
-- No keys, no constraints, nothing rejected. Parsing and typing happen in silver.
--   source_file   file name under data/stooq/
--   file_sha256   hash of the whole file
--   line_no       1 = header
--   line_text     the line, without the line break
-- Re-runs: a file whose hash is already loaded is skipped; a changed file is loaded as a new
-- version, nothing is deleted. Silver reads the newest version of each file.
--
-- Safe to re-run: CREATE ... IF NOT EXISTS only, never DROP.

CREATE TABLE IF NOT EXISTS bronze.stooq_file_raw (
    source_file TEXT,
    file_sha256 TEXT,
    line_no INTEGER,
    line_text TEXT,
    loaded_at TIMESTAMPTZ DEFAULT NOW()
);

COMMENT ON TABLE bronze.stooq_file_raw IS
'Stooq NG.F front-month futures daily table, one row per saved file line. Owner: Rohan.';
