CREATE TABLE IF NOT EXISTS silver.eia_henry_hub_daily (
    date DATE PRIMARY KEY, -- noqa: RF04
    price_usd_mmbtu NUMERIC,
    cleaned_at TIMESTAMPTZ DEFAULT NOW()
);

INSERT INTO silver.eia_henry_hub_daily (date, price_usd_mmbtu)
SELECT DISTINCT ON (date::DATE)
    date::DATE,
    CASE
        WHEN TRIM(price) ~ '^[0-9]+(\.[0-9]+)?$'
            THEN TRIM(price)::NUMERIC
    END AS price_usd_mmbtu
FROM bronze.eia_henry_hub_daily
WHERE date ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
ORDER BY date::DATE, loaded_at DESC
ON CONFLICT (date) DO UPDATE
    SET
        price_usd_mmbtu = excluded.price_usd_mmbtu,
        cleaned_at = NOW();

SELECT
    COUNT(*) AS total_rows,
    COUNT(*) FILTER (WHERE price_usd_mmbtu IS NULL) AS missing_prices
FROM silver.eia_henry_hub_daily;
