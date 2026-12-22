-- EIA Henry Hub daily natural gas prices
CREATE TABLE IF NOT EXISTS bronze.eia_henry_hub_daily (
    date TEXT, -- noqa: RF04
    price TEXT,
    source_url TEXT,
    source_file TEXT,
    record_sha256 TEXT,
    loaded_at TIMESTAMPTZ DEFAULT NOW()
);
