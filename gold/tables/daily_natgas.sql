-- gold.daily_natgas
-- Owner: Shanmukh. Built by gold/jobs/daily_natgas_build.py, which runs
-- gold/jobs/daily_natgas_build.sql. The serving table for day-by-day event views.
--
-- One row per calendar day from the first day of US degree-day data (2010-01-01) to the newest
-- day any column has a value for. gold.weekly_natgas holds one Friday close per week, which
-- hides a spike that comes and goes inside the week (Feb 2021: $23.86 on a Wednesday, $4.96 at
-- that Friday's close); this table keeps every day so an event can be looked at as it happened.
--
-- A row is keyed by the day a value DESCRIBES, not the day it became public: prices are
-- published the next business day and degree days two days later. Use gold.weekly_natgas for
-- anything that must only use what the market could see; use this table to look back at an
-- event.
--
--   calendar_day  the day the row describes
--   hh_price      Henry Hub spot price that day, $/MMBtu (silver.eia_spot_price_daily).
--                 NULL on weekends, holidays and days EIA published without a value
--   wti_price     Cushing WTI spot price that day, $/barrel; can be negative (2020-04-20)
--   hdd           US gas-weighted heating degree days that day (silver.noaa_degree_days_daily)
--   cdd           US population-weighted cooling degree days that day
-- The same two degree-day series gold.weekly_natgas sums into its 7-day columns.
--
-- Safe to re-run: CREATE ... IF NOT EXISTS only, never DROP.

CREATE TABLE IF NOT EXISTS gold.daily_natgas (
    calendar_day DATE NOT NULL,
    hh_price NUMERIC,
    wti_price NUMERIC,
    hdd INTEGER,
    cdd INTEGER,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT daily_natgas_pk PRIMARY KEY (calendar_day),
    CONSTRAINT daily_natgas_hh_ck CHECK (hh_price > 0),
    CONSTRAINT daily_natgas_degree_days_ck CHECK (hdd >= 0 AND cdd >= 0)
);

COMMENT ON TABLE gold.daily_natgas IS
'One row per calendar day: Henry Hub and WTI spot price and US degree days of that day, keyed '
'by the day described (not the day published). For day-by-day event views. Owner: Shanmukh.';
