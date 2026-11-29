-- silver.* -> gold.weekly_natgas. Run by gold/jobs/weekly_natgas_build.py (one transaction).
-- Column meanings are in gold/tables/weekly_natgas.sql.
--
-- Every source joins through silver.calendar_weekly's known_* columns, so a row only holds what
-- was public at that week's close. Safe to re-run: upsert on week_ending, nothing deleted.

INSERT INTO gold.weekly_natgas (
    week_ending, week_start, gas_season, price_close_date,
    hh_price, hh_change, hh_pct_change, hh_log_return, hh_week_high, hh_week_low,
    wti_price, wti_change, wti_pct_change, wti_log_return,
    storage_week, storage_release_date, storage_new_report, storage_bcf, storage_change_bcf,
    storage_change_5yr_avg_bcf, storage_surprise_bcf, storage_5yr_avg_bcf, storage_vs_5yr_avg_bcf,
    storage_week_hdd, storage_week_hdd_5yr_avg, storage_week_hdd_anomaly,
    storage_week_cdd, storage_week_cdd_5yr_avg, storage_week_cdd_anomaly,
    weather_through, hdd_7d, hdd_7d_5yr_avg, hdd_7d_anomaly, cdd_7d, cdd_7d_5yr_avg, cdd_7d_anomaly,
    cftc_report_date, cftc_release_date, cftc_new_report, cftc_prev_report_date,
    ng_open_interest, ng_mm_long, ng_mm_short, ng_mm_net, ng_mm_net_change, ng_mm_net_pct_oi,
    hh_log_return_cftc_window,
    wti_open_interest, wti_mm_net, wti_mm_net_change, wti_mm_net_pct_oi,
    wti_log_return_cftc_window
)
WITH
-- "same week in the 5 previous years": the weeks nearest the same calendar date
years_back (weeks_back) AS (
    VALUES (52), (104), (157), (209), (261)
),

price AS (
    SELECT
        price_date,
        commodity,
        price
    FROM silver.eia_spot_price_daily
    WHERE price IS NOT NULL
),

-- one row per week with the last Henry Hub and WTI price of that week
week_price AS (
    SELECT
        c.week_ending,
        hh.price AS hh_price,
        hh_range.week_high AS hh_week_high,
        hh_range.week_low AS hh_week_low,
        wti.price AS wti_price
    FROM silver.calendar_weekly AS c
    INNER JOIN price AS hh
        ON c.price_close_date = hh.price_date AND hh.commodity = 'natural_gas'
    LEFT JOIN LATERAL (
        SELECT
            MAX(p.price) AS week_high,
            MIN(p.price) AS week_low
        FROM price AS p
        WHERE
            p.commodity = 'natural_gas'
            AND p.price_date BETWEEN c.week_start AND c.week_ending
    ) AS hh_range ON TRUE
    LEFT JOIN LATERAL (
        SELECT p.price
        FROM price AS p
        WHERE
            p.commodity = 'wti_crude'
            AND p.price_date BETWEEN c.week_start AND c.week_ending
        ORDER BY p.price_date DESC
        LIMIT 1
    ) AS wti ON TRUE
),

storage AS (
    SELECT
        s.week_ending,
        s.release_date_est,
        s.working_gas_bcf,
        s.working_gas_bcf - p.working_gas_bcf AS change_bcf
    FROM silver.eia_storage_weekly AS s
    LEFT JOIN silver.eia_storage_weekly AS p
        ON s.week_ending - 7 = p.week_ending AND s.region = p.region
    WHERE s.region = 'lower_48'
),

storage_normal AS (
    SELECT
        s.week_ending,
        CASE WHEN COUNT(h.working_gas_bcf) = 5 THEN ROUND(AVG(h.working_gas_bcf), 1) END
            AS avg_bcf,
        CASE WHEN COUNT(h.change_bcf) = 5 THEN ROUND(AVG(h.change_bcf), 1) END AS avg_change_bcf
    FROM storage AS s
    CROSS JOIN years_back AS y
    LEFT JOIN storage AS h ON s.week_ending - 7 * y.weeks_back = h.week_ending
    GROUP BY s.week_ending
),

-- US degree days per day: gas-weighted heating, population-weighted cooling
degree_day AS (
    SELECT
        obs_date,
        MAX(hdd) FILTER (WHERE weighting = 'gas') AS hdd,
        MAX(cdd) FILTER (WHERE weighting = 'population') AS cdd
    FROM silver.noaa_degree_days_daily
    WHERE location = 'US'
    GROUP BY obs_date
),

-- 7-day sums ending on each day; NULL unless all 7 days are present
degree_day_7d AS (
    SELECT
        obs_date AS end_date,
        CASE
            WHEN COUNT(hdd) OVER last_7 = 7 AND MIN(obs_date) OVER last_7 = obs_date - 6
                THEN SUM(hdd) OVER last_7
        END AS hdd_7d,
        CASE
            WHEN COUNT(cdd) OVER last_7 = 7 AND MIN(obs_date) OVER last_7 = obs_date - 6
                THEN SUM(cdd) OVER last_7
        END AS cdd_7d
    FROM degree_day
    WINDOW last_7 AS (ORDER BY obs_date ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)
),

degree_day_normal AS (
    SELECT
        d.end_date,
        CASE WHEN COUNT(h.hdd_7d) = 5 THEN ROUND(AVG(h.hdd_7d), 1) END AS hdd_7d_avg,
        CASE WHEN COUNT(h.cdd_7d) = 5 THEN ROUND(AVG(h.cdd_7d), 1) END AS cdd_7d_avg
    FROM degree_day_7d AS d
    CROSS JOIN years_back AS y
    LEFT JOIN degree_day_7d AS h ON d.end_date - 7 * y.weeks_back = h.end_date
    GROUP BY d.end_date
),

-- each report with the report before it and the spot price on both report days
-- (the last priced day on or before the report day, at most 6 days back)
cftc AS (
    SELECT
        r.*,
        now_price.price AS price_at_report,
        prev_price.price AS price_at_prev_report
    FROM (
        SELECT
            report_date,
            commodity,
            release_date_est,
            open_interest,
            mm_long,
            mm_short,
            mm_net,
            LAG(report_date) OVER by_contract AS prev_report_date,
            mm_net - LAG(mm_net) OVER by_contract AS mm_net_change
        FROM silver.cftc_cot_weekly
        WINDOW by_contract AS (PARTITION BY contract_code ORDER BY report_date)
    ) AS r
    LEFT JOIN LATERAL (
        SELECT p.price
        FROM price AS p
        WHERE
            p.commodity = r.commodity
            AND p.price_date BETWEEN r.report_date - 6 AND r.report_date
        ORDER BY p.price_date DESC
        LIMIT 1
    ) AS now_price ON TRUE
    LEFT JOIN LATERAL (
        SELECT p.price
        FROM price AS p
        WHERE
            p.commodity = r.commodity
            AND p.price_date BETWEEN r.prev_report_date - 6 AND r.prev_report_date
        ORDER BY p.price_date DESC
        LIMIT 1
    ) AS prev_price ON TRUE
)

SELECT
    c.week_ending,
    c.week_start,
    c.gas_season,
    c.price_close_date,
    wp.hh_price,
    wp.hh_price - prev.hh_price AS hh_change,
    ROUND(100 * (wp.hh_price / prev.hh_price - 1), 4) AS hh_pct_change,
    ROUND(LN(wp.hh_price / prev.hh_price), 6) AS hh_log_return,
    wp.hh_week_high,
    wp.hh_week_low,
    wp.wti_price,
    CASE WHEN wp.wti_price > 0 AND prev.wti_price > 0 THEN wp.wti_price - prev.wti_price END
        AS wti_change,
    CASE
        WHEN wp.wti_price > 0 AND prev.wti_price > 0
            THEN ROUND(100 * (wp.wti_price / prev.wti_price - 1), 4)
    END AS wti_pct_change,
    CASE
        WHEN wp.wti_price > 0 AND prev.wti_price > 0
            THEN ROUND(LN(wp.wti_price / prev.wti_price), 6)
    END AS wti_log_return,
    st.week_ending AS storage_week,
    st.release_date_est AS storage_release_date,
    st.release_date_est > c.week_ending - 7 AS storage_new_report,
    st.working_gas_bcf AS storage_bcf,
    st.change_bcf AS storage_change_bcf,
    sn.avg_change_bcf AS storage_change_5yr_avg_bcf,
    st.change_bcf - sn.avg_change_bcf AS storage_surprise_bcf,
    sn.avg_bcf AS storage_5yr_avg_bcf,
    st.working_gas_bcf - sn.avg_bcf AS storage_vs_5yr_avg_bcf,
    sw.hdd_7d AS storage_week_hdd,
    swn.hdd_7d_avg AS storage_week_hdd_5yr_avg,
    sw.hdd_7d - swn.hdd_7d_avg AS storage_week_hdd_anomaly,
    sw.cdd_7d AS storage_week_cdd,
    swn.cdd_7d_avg AS storage_week_cdd_5yr_avg,
    sw.cdd_7d - swn.cdd_7d_avg AS storage_week_cdd_anomaly,
    c.known_weather_through AS weather_through,
    kw.hdd_7d,
    kwn.hdd_7d_avg AS hdd_7d_5yr_avg,
    kw.hdd_7d - kwn.hdd_7d_avg AS hdd_7d_anomaly,
    kw.cdd_7d,
    kwn.cdd_7d_avg AS cdd_7d_5yr_avg,
    kw.cdd_7d - kwn.cdd_7d_avg AS cdd_7d_anomaly,
    ng.report_date AS cftc_report_date,
    ng.release_date_est AS cftc_release_date,
    ng.release_date_est >= c.week_ending - 7 AS cftc_new_report,
    ng.prev_report_date AS cftc_prev_report_date,
    ng.open_interest AS ng_open_interest,
    ng.mm_long AS ng_mm_long,
    ng.mm_short AS ng_mm_short,
    ng.mm_net AS ng_mm_net,
    ng.mm_net_change AS ng_mm_net_change,
    ROUND(100.0 * ng.mm_net / NULLIF(ng.open_interest, 0), 4) AS ng_mm_net_pct_oi,
    ROUND(LN(ng.price_at_report / ng.price_at_prev_report), 6) AS hh_log_return_cftc_window,
    oil.open_interest AS wti_open_interest,
    oil.mm_net AS wti_mm_net,
    oil.mm_net_change AS wti_mm_net_change,
    ROUND(100.0 * oil.mm_net / NULLIF(oil.open_interest, 0), 4) AS wti_mm_net_pct_oi,
    CASE
        WHEN oil.price_at_report > 0 AND oil.price_at_prev_report > 0
            THEN ROUND(LN(oil.price_at_report / oil.price_at_prev_report), 6)
    END AS wti_log_return_cftc_window
FROM silver.calendar_weekly AS c
INNER JOIN week_price AS wp ON c.week_ending = wp.week_ending
LEFT JOIN week_price AS prev ON c.week_ending - 7 = prev.week_ending
LEFT JOIN storage AS st ON c.known_storage_week = st.week_ending
LEFT JOIN storage_normal AS sn ON c.known_storage_week = sn.week_ending
LEFT JOIN degree_day_7d AS sw ON c.known_storage_week = sw.end_date
LEFT JOIN degree_day_normal AS swn ON c.known_storage_week = swn.end_date
LEFT JOIN degree_day_7d AS kw ON c.known_weather_through = kw.end_date
LEFT JOIN degree_day_normal AS kwn ON c.known_weather_through = kwn.end_date
LEFT JOIN cftc AS ng
    ON c.known_cftc_report = ng.report_date AND ng.commodity = 'natural_gas'
LEFT JOIN cftc AS oil
    ON c.known_cftc_report = oil.report_date AND oil.commodity = 'wti_crude'
-- finished weeks only: prices must be loaded through the week's Friday, otherwise the "close"
-- would be a mid-week price
WHERE
    c.week_ending <= (
        SELECT MAX(p.price_date)
        FROM price AS p
        WHERE p.commodity = 'natural_gas'
    )
ON CONFLICT (week_ending) DO UPDATE SET
    week_start = excluded.week_start,
    gas_season = excluded.gas_season,
    price_close_date = excluded.price_close_date,
    hh_price = excluded.hh_price,
    hh_change = excluded.hh_change,
    hh_pct_change = excluded.hh_pct_change,
    hh_log_return = excluded.hh_log_return,
    hh_week_high = excluded.hh_week_high,
    hh_week_low = excluded.hh_week_low,
    wti_price = excluded.wti_price,
    wti_change = excluded.wti_change,
    wti_pct_change = excluded.wti_pct_change,
    wti_log_return = excluded.wti_log_return,
    storage_week = excluded.storage_week,
    storage_release_date = excluded.storage_release_date,
    storage_new_report = excluded.storage_new_report,
    storage_bcf = excluded.storage_bcf,
    storage_change_bcf = excluded.storage_change_bcf,
    storage_change_5yr_avg_bcf = excluded.storage_change_5yr_avg_bcf,
    storage_surprise_bcf = excluded.storage_surprise_bcf,
    storage_5yr_avg_bcf = excluded.storage_5yr_avg_bcf,
    storage_vs_5yr_avg_bcf = excluded.storage_vs_5yr_avg_bcf,
    storage_week_hdd = excluded.storage_week_hdd,
    storage_week_hdd_5yr_avg = excluded.storage_week_hdd_5yr_avg,
    storage_week_hdd_anomaly = excluded.storage_week_hdd_anomaly,
    storage_week_cdd = excluded.storage_week_cdd,
    storage_week_cdd_5yr_avg = excluded.storage_week_cdd_5yr_avg,
    storage_week_cdd_anomaly = excluded.storage_week_cdd_anomaly,
    weather_through = excluded.weather_through,
    hdd_7d = excluded.hdd_7d,
    hdd_7d_5yr_avg = excluded.hdd_7d_5yr_avg,
    hdd_7d_anomaly = excluded.hdd_7d_anomaly,
    cdd_7d = excluded.cdd_7d,
    cdd_7d_5yr_avg = excluded.cdd_7d_5yr_avg,
    cdd_7d_anomaly = excluded.cdd_7d_anomaly,
    cftc_report_date = excluded.cftc_report_date,
    cftc_release_date = excluded.cftc_release_date,
    cftc_new_report = excluded.cftc_new_report,
    cftc_prev_report_date = excluded.cftc_prev_report_date,
    ng_open_interest = excluded.ng_open_interest,
    ng_mm_long = excluded.ng_mm_long,
    ng_mm_short = excluded.ng_mm_short,
    ng_mm_net = excluded.ng_mm_net,
    ng_mm_net_change = excluded.ng_mm_net_change,
    ng_mm_net_pct_oi = excluded.ng_mm_net_pct_oi,
    hh_log_return_cftc_window = excluded.hh_log_return_cftc_window,
    wti_open_interest = excluded.wti_open_interest,
    wti_mm_net = excluded.wti_mm_net,
    wti_mm_net_change = excluded.wti_mm_net_change,
    wti_mm_net_pct_oi = excluded.wti_mm_net_pct_oi,
    wti_log_return_cftc_window = excluded.wti_log_return_cftc_window,
    updated_at = NOW();
