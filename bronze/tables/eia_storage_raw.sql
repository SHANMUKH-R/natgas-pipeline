-- bronze.eia_storage_weekly
-- Owner: Grace
-- Source: EIA Weekly Working Gas in Underground Storage
-- Source file: NG_STOR_WKLY_S1_W.xls
-- Units: Billion Cubic Feet (Bcf)
-- Raw values stored as text; cleaning happens in silver.

CREATE TABLE IF NOT EXISTS bronze.eia_storage_weekly (
    date TEXT, -- noqa: RF04
    lower_48 TEXT,
    east TEXT,
    midwest TEXT,
    mountain TEXT,
    pacific TEXT,
    south_central TEXT,
    south_central_salt TEXT,
    south_central_nonsalt TEXT,
    source_url TEXT,
    source_file TEXT,
    record_sha256 TEXT,
    loaded_at TIMESTAMPTZ DEFAULT NOW()
);
