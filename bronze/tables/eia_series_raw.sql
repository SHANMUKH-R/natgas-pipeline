-- bronze.eia_series_raw
-- Source: U.S. Energy Information Administration open data API v2, https://api.eia.gov/v2/
-- (free key, kept in .env as EIA_API_KEY).
-- Extract scope (documented, not a rejection): three series, each from its first published
-- period to the latest:
--   RNGWHHD               Henry Hub natural gas spot price, daily      route natural-gas/pri/fut
--   RWTC                  Cushing, OK WTI crude oil spot price, daily  route petroleum/pri/spt
--   NW2_EPG0_SWO_R48_BCF  Lower 48 working gas in storage, weekly      route natural-gas/stor/wkly
--
-- As published: one row per API record, one TEXT column per published field. The API writes
-- some field names with a hyphen ("area-name"); the column uses an underscore, nothing else is
-- renamed. Values stay as the API sent them, written as text; a field the API sent as null or
-- left out is NULL. No keys, no constraints, nothing rejected. Typing and cleaning happen in
-- silver.
--
-- Lineage columns: route (API route the record came from), source_url (the page request,
-- without the key), record_sha256 (hash of the record as published), loaded_at.
-- Re-runs: the job skips a record whose latest loaded version (same series + period) has the
-- same hash, so a re-run adds no duplicate rows. A record EIA has revised has a new hash and is
-- loaded again as a new version; silver reads only the latest loaded version.
--
-- Safe to re-run: CREATE ... IF NOT EXISTS only, never DROP.

-- Column names are the API's field names (period, process), so the keyword rule is off here.
-- noqa: disable=RF04
CREATE TABLE IF NOT EXISTS bronze.eia_series_raw (
    route TEXT,
    source_url TEXT,
    record_sha256 TEXT,
    loaded_at TIMESTAMPTZ DEFAULT NOW(),
    -- published fields start here (the ingest job reads this list)
    period TEXT,
    duoarea TEXT,
    area_name TEXT,
    product TEXT,
    product_name TEXT,
    process TEXT,
    process_name TEXT,
    series TEXT,
    series_description TEXT,
    value TEXT,
    units TEXT
);

COMMENT ON TABLE bronze.eia_series_raw IS
'EIA API records as published (Henry Hub and WTI daily spot prices, weekly gas storage).';
