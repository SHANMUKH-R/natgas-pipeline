-- silver.eia_spot_price_daily
-- Built by silver/jobs/eia_clean.py from bronze.eia_series_raw (latest loaded version of each
-- record only).
--
-- One row per commodity and trading day:
--   price_date  the trading day the price is for (EIA "period")
--   commodity   stable label, the same ones silver.cftc_cot_weekly uses:
--               'natural_gas'  Henry Hub spot (EIA series RNGWHHD), dollars per million Btu
--               'wti_crude'    Cushing, OK WTI spot (EIA series RWTC), dollars per barrel
--   price       as published, typed. NULL when EIA published the day without a value.
--               WTI can be negative (2020-04-20); natural gas must be above zero.
--   unit        the unit text EIA publishes for the series
-- Days EIA does not publish (weekends, holidays) have no row.
--
-- Safe to re-run: CREATE ... IF NOT EXISTS only, never DROP.

CREATE TABLE IF NOT EXISTS silver.eia_spot_price_daily (
    price_date DATE NOT NULL,
    commodity TEXT NOT NULL,
    series_id TEXT NOT NULL,
    price NUMERIC,
    unit TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT eia_spot_price_daily_pk PRIMARY KEY (price_date, commodity),
    CONSTRAINT eia_spot_price_daily_series_ck CHECK (
        (series_id = 'RNGWHHD' AND commodity = 'natural_gas')
        OR (series_id = 'RWTC' AND commodity = 'wti_crude')
    ),
    CONSTRAINT eia_spot_price_daily_gas_ck CHECK (commodity <> 'natural_gas' OR price > 0)
);

COMMENT ON TABLE silver.eia_spot_price_daily IS
'EIA daily spot prices: Henry Hub natural gas and Cushing WTI crude, typed.';
