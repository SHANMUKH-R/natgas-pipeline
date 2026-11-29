-- silver.calendar_weekly
-- Owner: Sravana. Built by silver/jobs/calendar_build.py from silver.eia_storage_weekly,
-- silver.cftc_cot_weekly and silver.eia_spot_price_daily. The shared weekly calendar: gold
-- tables join every source through it so a week only uses data that was public at the time.
--
-- One row per week. A week runs Saturday to Friday, the same week EIA storage uses, from
-- 2010-01-01 (a Friday, the first storage week) to the last finished week (the latest Friday
-- before the run date), so no row has known_weather_through in the future.
--   week_ending        the Friday that ends the week (key)
--   week_start         the Saturday that starts it (week_ending - 6)
--   week_of_year       ISO week number of week_ending (1..53), for weather normals by week
--   gas_season         'withdrawal' (week_ending in Nov..Mar) or 'injection' (Apr..Oct)
--   price_close_date   last day of the week with a Henry Hub spot row; NULL if none loaded
--
-- What each source published ABOUT this week, and when:
--   storage_release_date / _basis  EIA storage report for this week_ending (copied from
--                      silver.eia_storage_weekly; normally the Thursday after, 10:30 AM ET)
--   cftc_report_date   the natural gas positions report whose "as of" day is in this week
--                      (normally the Tuesday); cftc_release_date / _basis copied from
--                      silver.cftc_cot_weekly (normally that Friday, 3:30 PM ET)
--   weather_release_date_est  week_ending + 2: NOAA CPC daily files update about 3 AM ET with
--                      data through two days earlier, so the week's last day appears Sunday
--
-- What was PUBLIC by the close of this week (Friday, 2:30 PM ET NYMEX settle). Join on these
-- to avoid look-ahead:
--   known_storage_week   latest storage week_ending released on or before week_ending
--                        (a 10:30 AM release is before the close). Normally week_ending - 7.
--   known_cftc_report    latest report_date released before week_ending (a 3:30 PM Friday
--                        release is after the close). Normally week_ending - 10.
--   known_weather_through  last weather day public by the close: week_ending - 2 (Wednesday)
-- Our price so far is the EIA Henry Hub spot price, which trades mostly in the morning, not at
-- the futures settle; so in weeks when EIA released storage on a Friday, that Friday's spot
-- price may be set before the report counted in known_storage_week.
--
-- Release dates are the sources' published schedules, not confirmed timestamps (see the
-- quality log). Safe to re-run: CREATE ... IF NOT EXISTS only, never DROP.

CREATE TABLE IF NOT EXISTS silver.calendar_weekly (
    week_ending DATE NOT NULL,
    week_start DATE NOT NULL,
    week_of_year SMALLINT NOT NULL,
    gas_season TEXT NOT NULL,
    price_close_date DATE,
    storage_release_date DATE,
    storage_release_basis TEXT,
    cftc_report_date DATE,
    cftc_release_date DATE,
    cftc_release_basis TEXT,
    weather_release_date_est DATE NOT NULL,
    known_storage_week DATE,
    known_cftc_report DATE,
    known_weather_through DATE NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT calendar_weekly_pk PRIMARY KEY (week_ending),
    CONSTRAINT calendar_weekly_friday_ck CHECK (EXTRACT(ISODOW FROM week_ending) = 5),
    CONSTRAINT calendar_weekly_start_ck CHECK (week_start = week_ending - 6),
    CONSTRAINT calendar_weekly_season_ck CHECK (gas_season IN ('withdrawal', 'injection')),
    CONSTRAINT calendar_weekly_price_ck
    CHECK (price_close_date BETWEEN week_start AND week_ending),
    CONSTRAINT calendar_weekly_storage_ck CHECK (storage_release_date > week_ending),
    CONSTRAINT calendar_weekly_cftc_ck CHECK (
        cftc_report_date BETWEEN week_start AND week_ending
        AND cftc_release_date > cftc_report_date
    ),
    CONSTRAINT calendar_weekly_known_ck CHECK (
        known_storage_week < week_ending
        AND known_cftc_report < week_ending
        AND known_weather_through < week_ending
    )
);

COMMENT ON TABLE silver.calendar_weekly IS
'Shared weekly calendar (Sat..Fri weeks) with each source''s release date and what was public '
'by each week''s close. Owner: Sravana.';
