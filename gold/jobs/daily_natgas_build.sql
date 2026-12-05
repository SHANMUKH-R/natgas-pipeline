-- silver.* -> gold.daily_natgas. Run by gold/jobs/daily_natgas_build.py (one transaction).
-- Column meanings are in gold/tables/daily_natgas.sql.
--
-- Every calendar day from the first day of US degree-day data to the newest day either source
-- has, so there are no gaps even where a column has no value (weekends have no price).
-- Safe to re-run: upsert on calendar_day, nothing deleted.

INSERT INTO gold.daily_natgas (calendar_day, hh_price, wti_price, hdd, cdd)
WITH prices AS (
    SELECT
        p.price_date,
        MAX(p.price) FILTER (WHERE p.commodity = 'natural_gas') AS hh_price,
        MAX(p.price) FILTER (WHERE p.commodity = 'wti_crude') AS wti_price
    FROM silver.eia_spot_price_daily AS p
    GROUP BY p.price_date
),

weather AS (
    SELECT
        w.obs_date,
        MAX(w.hdd) FILTER (WHERE w.weighting = 'gas') AS hdd,
        MAX(w.cdd) FILTER (WHERE w.weighting = 'population') AS cdd
    FROM silver.noaa_degree_days_daily AS w
    WHERE w.location = 'US'
    GROUP BY w.obs_date
),

bounds AS (
    SELECT
        (SELECT MIN(w.obs_date) FROM weather AS w) AS first_day,
        GREATEST(
            (SELECT MAX(w.obs_date) FROM weather AS w),
            (SELECT MAX(p.price_date) FROM prices AS p)
        ) AS last_day
)

SELECT
    d.calendar_day::DATE AS calendar_day,
    p.hh_price,
    p.wti_price,
    w.hdd,
    w.cdd
FROM bounds AS b
CROSS JOIN LATERAL GENERATE_SERIES(b.first_day, b.last_day, INTERVAL '1 day') AS d (calendar_day)
LEFT JOIN prices AS p
    ON p.price_date = d.calendar_day::DATE
LEFT JOIN weather AS w
    ON w.obs_date = d.calendar_day::DATE
ON CONFLICT (calendar_day) DO UPDATE SET
    hh_price = excluded.hh_price,
    wti_price = excluded.wti_price,
    hdd = excluded.hdd,
    cdd = excluded.cdd,
    updated_at = NOW();
