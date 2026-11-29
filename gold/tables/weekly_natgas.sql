-- gold.weekly_natgas
-- Owner: Shanmukh. Built by gold/jobs/weekly_natgas_build.py, which runs
-- gold/jobs/weekly_natgas_build.sql. The serving table for the four project questions.
--
-- One row per week (Saturday to Friday, keyed by the Friday, from silver.calendar_weekly) that
-- has a Henry Hub price. A row holds what was PUBLIC at that Friday's close, so a model fitted
-- on one row never uses a number the market could not have seen (no look-ahead).
--
-- Prices (silver.eia_spot_price_daily)
--   hh_price          Henry Hub spot on price_close_date, the last priced day of the week, $/MMBtu
--   hh_change         hh_price minus the previous week's hh_price, $/MMBtu
--   hh_pct_change     the same change in percent
--   hh_log_return     LN(hh_price / previous hh_price); adds up across weeks, unlike percent
--   hh_week_high / hh_week_low  highest and lowest daily price inside the week. A spike can
--                     come and go between two Fridays (Feb 2021: $23.86 on a Wednesday,
--                     $4.96 at that Friday's close), so week-to-week change alone hides it.
--   wti_*             the same for WTI crude, $/barrel. Change columns are NULL when either
--                     price is zero or negative (a percent of a negative price means nothing).
--
-- Storage (silver.eia_storage_weekly, Lower 48): the newest report public at the close
--   storage_week                the week the report measures (calendar known_storage_week,
--                               normally the Friday before)
--   storage_new_report          TRUE when that report came out since the previous close
--   storage_bcf                 working gas in storage, billion cubic feet
--   storage_change_bcf          storage_bcf minus the week before (injection +, withdrawal -)
--   storage_change_5yr_avg_bcf  average change of the same week in the 5 previous years
--   storage_surprise_bcf        storage_change_bcf - storage_change_5yr_avg_bcf
--   storage_5yr_avg_bcf         average level of the same week in the 5 previous years
--   storage_vs_5yr_avg_bcf      storage_bcf - storage_5yr_avg_bcf (surplus +, deficit -)
--
-- Weather (silver.noaa_degree_days_daily, US): hdd = gas-weighted heating degree days,
-- cdd = population-weighted cooling degree days, each summed over 7 days
--   storage_week_hdd / _cdd  the 7 days of storage_week: the weather behind that storage change
--   hdd_7d / cdd_7d          the newest 7 days public at the close, ending weather_through
--                            (calendar known_weather_through, normally the Wednesday)
--   *_5yr_avg                average of the same 7 days in the 5 previous years
--   *_anomaly                value - 5-year average (colder than normal = positive hdd anomaly)
--
-- Trader positions (silver.cftc_cot_weekly, managed money = "hedge funds"): the newest report
-- public at the close
--   cftc_report_date       the day positions were counted (calendar known_cftc_report, normally
--                          the Tuesday of the week before)
--   cftc_new_report        TRUE when that report came out since the previous close
--   cftc_prev_report_date  the report before it
--   ng_mm_net              natural gas: managed money long minus short, contracts
--   ng_mm_net_change       ng_mm_net minus its value in the report before
--   ng_mm_net_pct_oi       ng_mm_net as a percent of open interest
--   hh_log_return_cftc_window  Henry Hub log return from cftc_prev_report_date to
--                          cftc_report_date: the price move over the same days the position
--                          changed. Use it to test whether funds FOLLOW price; use hh_log_return
--                          of this row (the week after the report came out) to test whether
--                          they LEAD it.
--   wti_mm_*, wti_log_return_cftc_window  the same for WTI crude
--
-- "Same week in the 5 previous years" = the Fridays (or 7-day windows) 52, 104, 157, 209 and
-- 261 weeks earlier, the weeks nearest the same calendar date. Only earlier years are used, so
-- these columns are NULL until five earlier years exist (storage and weather start in 2010, so
-- from January 2015), and NULL when any of the five is missing.
--
-- Safe to re-run: CREATE ... IF NOT EXISTS only, never DROP.

CREATE TABLE IF NOT EXISTS gold.weekly_natgas (
    week_ending DATE NOT NULL,
    week_start DATE NOT NULL,
    gas_season TEXT NOT NULL,
    price_close_date DATE NOT NULL,
    hh_price NUMERIC NOT NULL,
    hh_change NUMERIC,
    hh_pct_change NUMERIC,
    hh_log_return NUMERIC,
    hh_week_high NUMERIC NOT NULL,
    hh_week_low NUMERIC NOT NULL,
    wti_price NUMERIC,
    wti_change NUMERIC,
    wti_pct_change NUMERIC,
    wti_log_return NUMERIC,
    storage_week DATE,
    storage_release_date DATE,
    storage_new_report BOOLEAN,
    storage_bcf NUMERIC,
    storage_change_bcf NUMERIC,
    storage_change_5yr_avg_bcf NUMERIC,
    storage_surprise_bcf NUMERIC,
    storage_5yr_avg_bcf NUMERIC,
    storage_vs_5yr_avg_bcf NUMERIC,
    storage_week_hdd INTEGER,
    storage_week_hdd_5yr_avg NUMERIC,
    storage_week_hdd_anomaly NUMERIC,
    storage_week_cdd INTEGER,
    storage_week_cdd_5yr_avg NUMERIC,
    storage_week_cdd_anomaly NUMERIC,
    weather_through DATE NOT NULL,
    hdd_7d INTEGER,
    hdd_7d_5yr_avg NUMERIC,
    hdd_7d_anomaly NUMERIC,
    cdd_7d INTEGER,
    cdd_7d_5yr_avg NUMERIC,
    cdd_7d_anomaly NUMERIC,
    cftc_report_date DATE,
    cftc_release_date DATE,
    cftc_new_report BOOLEAN,
    cftc_prev_report_date DATE,
    ng_open_interest INTEGER,
    ng_mm_long INTEGER,
    ng_mm_short INTEGER,
    ng_mm_net INTEGER,
    ng_mm_net_change INTEGER,
    ng_mm_net_pct_oi NUMERIC,
    hh_log_return_cftc_window NUMERIC,
    wti_open_interest INTEGER,
    wti_mm_net INTEGER,
    wti_mm_net_change INTEGER,
    wti_mm_net_pct_oi NUMERIC,
    wti_log_return_cftc_window NUMERIC,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT weekly_natgas_pk PRIMARY KEY (week_ending),
    CONSTRAINT weekly_natgas_friday_ck CHECK (EXTRACT(ISODOW FROM week_ending) = 5),
    CONSTRAINT weekly_natgas_week_ck CHECK (
        week_start = week_ending - 6 AND price_close_date BETWEEN week_start AND week_ending
    ),
    CONSTRAINT weekly_natgas_season_ck CHECK (gas_season IN ('withdrawal', 'injection')),
    CONSTRAINT weekly_natgas_price_ck CHECK (
        hh_week_low > 0 AND hh_price BETWEEN hh_week_low AND hh_week_high
    ),
    -- no look-ahead: storage (10:30 AM) is public on its release day, CFTC (3:30 PM) only from
    -- the day after, weather two days after the day it describes
    CONSTRAINT weekly_natgas_public_ck CHECK (
        storage_week < week_ending
        AND storage_release_date <= week_ending
        AND cftc_report_date < cftc_release_date
        AND cftc_release_date < week_ending
        AND weather_through <= week_ending - 2
    ),
    CONSTRAINT weekly_natgas_surprise_ck CHECK (
        storage_surprise_bcf = storage_change_bcf - storage_change_5yr_avg_bcf
        AND storage_vs_5yr_avg_bcf = storage_bcf - storage_5yr_avg_bcf
    )
);

COMMENT ON TABLE gold.weekly_natgas IS
'One row per week: Henry Hub and WTI price change, storage surprise, degree-day anomaly and '
'hedge-fund net position, each as public at the Friday close. Owner: Shanmukh.';
