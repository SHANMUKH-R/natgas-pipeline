-- silver.noaa_degree_days_daily
-- Owner: Sravana. Built by silver/jobs/noaa_clean.py from bronze.noaa_degree_days_raw
-- (latest loaded version of each file only).
--
-- One row per day, location and weighting:
--   location  'US' (NOAA's CONUS row), 'PA', 'TX', 'NY', 'CA'
--   weighting 'population' or 'gas', read from each file's "Weights:" header line
--   hdd / cdd heating / cooling degree days (degrees F below / above 65), read from the
--             file's "Product:" header line. Gas weighting exists for US heating only,
--             so gas rows have cdd NULL.
-- A value that is not a plain whole number in 0..150 (blank, M, -9999, ...) becomes NULL
-- and is counted by quality/noaa_checks.py.
--
-- Safe to re-run: CREATE ... IF NOT EXISTS only, never DROP.

CREATE TABLE IF NOT EXISTS silver.noaa_degree_days_daily (
    obs_date DATE NOT NULL,
    location TEXT NOT NULL, -- noqa: RF04
    weighting TEXT NOT NULL,
    hdd INTEGER,
    cdd INTEGER,
    hdd_source_file TEXT,
    cdd_source_file TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT noaa_degree_days_daily_pk PRIMARY KEY (obs_date, location, weighting),
    CONSTRAINT noaa_degree_days_daily_location_ck
    CHECK (location IN ('US', 'PA', 'TX', 'NY', 'CA')),
    CONSTRAINT noaa_degree_days_daily_weighting_ck CHECK (weighting IN ('population', 'gas')),
    CONSTRAINT noaa_degree_days_daily_hdd_ck CHECK (hdd BETWEEN 0 AND 150),
    CONSTRAINT noaa_degree_days_daily_cdd_ck CHECK (cdd BETWEEN 0 AND 150),
    CONSTRAINT noaa_degree_days_daily_gas_us_ck
    CHECK (weighting = 'population' OR (location = 'US' AND cdd IS NULL))
);

COMMENT ON TABLE silver.noaa_degree_days_daily IS
'NOAA CPC daily HDD/CDD by day, location (US/PA/TX/NY/CA) and weighting. Owner: Sravana.';
