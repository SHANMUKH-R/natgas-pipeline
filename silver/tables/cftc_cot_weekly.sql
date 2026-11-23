-- silver.cftc_cot_weekly
-- Owner: Shanmukh. Built by silver/jobs/cftc_clean.py from bronze.cftc_cot_raw
-- (latest loaded version of each record only).
--
-- One row per weekly report and contract:
--   report_date       the day the positions were counted ("as of"), normally a Tuesday
--   release_date_est  the day CFTC published the report. Use this, not report_date, when
--                     lining positions up with prices (no look-ahead).
--   release_date_basis  how release_date_est was set:
--                     'weekly_schedule'      the normal rule: the Friday of the same week
--                                            (= report_date + 3 days for a Tuesday)
--                     'cftc_notice'          CFTC rescheduled this report and stated the date
--                     'cftc_notice_derived'  CFTC stated only a catch-up pattern; the date is
--                                            worked out from it and never set early
--                     Late weeks (shutdowns in 2013, 2018-19 and 2025, the 2023 outage) come
--                     from silver/reference/cftc_release_overrides.csv, one CFTC source per row.
--                     Ordinary holiday weeks still use the Friday rule and can be 1-3 days early.
--   contract_code     CFTC contract market code, trimmed: '023651' or '067651'
--   commodity         stable label from the code ('natural_gas', 'wti_crude'); the published
--                     market name changed in February 2022, so never filter on market_name
--   positions         contracts held, by trader category (producer/merchant, swap dealer,
--                     managed money = "hedge funds", other reportable, non-reportable)
--   mm_net            managed money long minus short, computed by the database
--   chg_*             CFTC's own week-over-week change; NULL in the first report (2006-06-13)
-- Left out on purpose: the crop-year split columns (_old / _other), which only matter for
-- agricultural contracts (checked by quality/cftc_checks.py: _old always equals _all here),
-- and the percent-of-open-interest and concentration columns, which can be recomputed.
--
-- Safe to re-run: the table and its rows are never dropped. The release-date rule is replaced
-- in place (DROP CONSTRAINT IF EXISTS, then ADD), which also upgrades an older copy of the table.

CREATE TABLE IF NOT EXISTS silver.cftc_cot_weekly (
    report_date DATE NOT NULL,
    release_date_est DATE NOT NULL,
    release_date_basis TEXT NOT NULL DEFAULT 'weekly_schedule',
    contract_code TEXT NOT NULL,
    commodity TEXT NOT NULL,
    market_name TEXT NOT NULL,
    open_interest INTEGER NOT NULL,
    prod_merc_long INTEGER NOT NULL,
    prod_merc_short INTEGER NOT NULL,
    swap_long INTEGER NOT NULL,
    swap_short INTEGER NOT NULL,
    swap_spread INTEGER NOT NULL,
    mm_long INTEGER NOT NULL,
    mm_short INTEGER NOT NULL,
    mm_spread INTEGER NOT NULL,
    mm_net INTEGER GENERATED ALWAYS AS (mm_long - mm_short) STORED,
    other_long INTEGER NOT NULL,
    other_short INTEGER NOT NULL,
    other_spread INTEGER NOT NULL,
    nonrept_long INTEGER NOT NULL,
    nonrept_short INTEGER NOT NULL,
    chg_open_interest INTEGER,
    chg_mm_long INTEGER,
    chg_mm_short INTEGER,
    traders_total INTEGER,
    traders_mm_long INTEGER,
    traders_mm_short INTEGER,
    bronze_id TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT cftc_cot_weekly_pk PRIMARY KEY (report_date, contract_code),
    CONSTRAINT cftc_cot_weekly_bronze_id_uq UNIQUE (bronze_id),
    CONSTRAINT cftc_cot_weekly_contract_ck CHECK (
        (contract_code = '023651' AND commodity = 'natural_gas')
        OR (contract_code = '067651' AND commodity = 'wti_crude')
    ),
    CONSTRAINT cftc_cot_weekly_positions_ck CHECK (
        LEAST(
            open_interest, prod_merc_long, prod_merc_short, swap_long, swap_short, swap_spread,
            mm_long, mm_short, mm_spread, other_long, other_short, other_spread,
            nonrept_long, nonrept_short
        ) >= 0
    )
);

ALTER TABLE silver.cftc_cot_weekly
ADD COLUMN IF NOT EXISTS release_date_basis TEXT NOT NULL DEFAULT 'weekly_schedule';

ALTER TABLE silver.cftc_cot_weekly
DROP CONSTRAINT IF EXISTS cftc_cot_weekly_release_ck;

ALTER TABLE silver.cftc_cot_weekly
ADD CONSTRAINT cftc_cot_weekly_release_ck CHECK (
    release_date_est > report_date
    AND release_date_basis IN ('weekly_schedule', 'cftc_notice', 'cftc_notice_derived')
    AND (
        release_date_basis <> 'weekly_schedule'
        OR (release_date_est - report_date <= 6 AND EXTRACT(ISODOW FROM release_date_est) = 5)
    )
);

COMMENT ON TABLE silver.cftc_cot_weekly IS
'CFTC weekly trader positions for NG and WTI futures, typed, with an estimated release date.';
