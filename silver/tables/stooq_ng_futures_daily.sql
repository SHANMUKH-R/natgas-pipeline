-- silver.stooq_ng_futures_daily
-- Owner: Rohan. Built by silver/jobs/stooq_clean.py from the newest version of each file in
-- bronze.stooq_file_raw.
-- One row per trading day of the continuous front-month NYMEX natural gas futures (Stooq NG.F).
--   trade_date   trading date as Stooq shows it
--   open_price, high_price, low_price, close_price   $/MMBtu
--                close_price is Stooq's daily close. Kalshi's rules name the 5 PM ET
--                front-month price; how closely the two agree is measured against Kalshi's
--                published settlement values (quality check ng_futures_kalshi_settlement)
--   source_file, bronze_sha256   the bronze file the row came from
-- Continuous contract: NG.F moves to the next month when the front month expires (a few
-- business days before the month starts), so a change across a roll mixes two contracts.
--
-- Safe to re-run: CREATE ... IF NOT EXISTS only, never DROP.

CREATE TABLE IF NOT EXISTS silver.stooq_ng_futures_daily (
    trade_date DATE NOT NULL,
    open_price NUMERIC,
    high_price NUMERIC,
    low_price NUMERIC,
    close_price NUMERIC NOT NULL,
    source_file TEXT NOT NULL,
    bronze_sha256 TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT stooq_ng_futures_daily_pk PRIMARY KEY (trade_date),
    CONSTRAINT stooq_ng_futures_daily_close_ck CHECK (close_price > 0),
    CONSTRAINT stooq_ng_futures_daily_prices_ck CHECK (
        (open_price IS NULL OR open_price > 0)
        AND (high_price IS NULL OR high_price > 0)
        AND (low_price IS NULL OR low_price > 0)
    ),
    CONSTRAINT stooq_ng_futures_daily_range_ck CHECK (
        high_price IS NULL OR low_price IS NULL OR high_price >= low_price
    )
);

COMMENT ON TABLE silver.stooq_ng_futures_daily IS
'Front-month NYMEX natural gas futures (Stooq NG.F), one row per trading day. Owner: Rohan.';
