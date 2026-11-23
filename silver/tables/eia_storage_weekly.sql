-- silver.eia_storage_weekly
-- Built by silver/jobs/eia_clean.py from bronze.eia_series_raw (latest loaded version of each
-- record only).
--
-- One row per region and week:
--   week_ending         the day the inventory was measured (EIA "period"), normally a Friday
--   region              'lower_48' (EIA series NW2_EPG0_SWO_R48_BCF); regions can be added later
--   working_gas_bcf     working gas in underground storage, billion cubic feet. NULL when EIA
--                       published the week without a value.
--   release_date_est    the day EIA published the number. Use this, not week_ending, when
--                       lining storage up with prices (no look-ahead).
--   release_date_basis  how release_date_est was set:
--                       'weekly_schedule'  the normal rule: the first Thursday after
--                                          week_ending (= week_ending + 6 days for a Friday)
--                       'eia_schedule'     EIA moved this week's report for a holiday; the date
--                                          is the one on EIA's holiday release schedule
--                       Holiday weeks come from
--                       silver/reference/eia_storage_release_overrides.csv, one EIA source per
--                       row. Unplanned delays are not on that schedule (see the quality log).
--   unit                the unit text EIA publishes for the series
--
-- Safe to re-run: the table and its rows are never dropped. The release-date rule is replaced
-- in place (DROP CONSTRAINT IF EXISTS, then ADD), which also upgrades an older copy of the table.

CREATE TABLE IF NOT EXISTS silver.eia_storage_weekly (
    week_ending DATE NOT NULL,
    region TEXT NOT NULL,
    series_id TEXT NOT NULL,
    working_gas_bcf NUMERIC,
    release_date_est DATE NOT NULL,
    release_date_basis TEXT NOT NULL DEFAULT 'weekly_schedule',
    unit TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT eia_storage_weekly_pk PRIMARY KEY (week_ending, region),
    CONSTRAINT eia_storage_weekly_series_ck CHECK (
        series_id = 'NW2_EPG0_SWO_R48_BCF' AND region = 'lower_48'
    ),
    CONSTRAINT eia_storage_weekly_value_ck CHECK (working_gas_bcf > 0)
);

ALTER TABLE silver.eia_storage_weekly
DROP CONSTRAINT IF EXISTS eia_storage_weekly_release_ck;

ALTER TABLE silver.eia_storage_weekly
ADD CONSTRAINT eia_storage_weekly_release_ck CHECK (
    release_date_est > week_ending
    AND release_date_est - week_ending <= 14
    AND release_date_basis IN ('weekly_schedule', 'eia_schedule')
    AND (
        release_date_basis <> 'weekly_schedule'
        OR (release_date_est - week_ending <= 7 AND EXTRACT(ISODOW FROM release_date_est) = 4)
    )
);

COMMENT ON TABLE silver.eia_storage_weekly IS
'EIA weekly working gas in underground storage, typed, with an estimated release date.';
