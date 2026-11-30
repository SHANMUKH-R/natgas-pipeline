-- gold.pm_implied_price
-- Owner: Rohan. Built by gold/jobs/pm_build.py from silver.pm_market, pm_price and
-- silver.stooq_ng_futures_daily.
-- One row per Kalshi monthly event per day: the gas price the market expected at month end.
-- Each Kalshi event is a ladder of "close above $X" markets, so P(above X) falls as X rises.
--   n_crossings     strikes where P(above) drops from >= 0.50 to < 0.50 at the next strike. A
--                   clean ladder has exactly 1; more come from empty-book bid/ask midpoints
--                   (about 0.495 to 0.505) on far strikes, 0 means it never crosses
--   implied_median  the price where P(above) crosses 0.50, linearly interpolated between the
--                   two strikes around the crossing; NULL unless n_crossings = 1
--   n_strikes       strikes priced that day; p_lowest_strike / p_highest_strike show whether
--                   the ladder covers the whole distribution
--   futures_close   nearest-month NYMEX futures close on price_date (last trading day on or
--                   before it). Only from the contract switch near month end (FUT-7) is this
--                   the contract the event settles on; earlier it is the expiring contract
--   futures_date    the trading day futures_close is from
--   expiry_date     third-last CME business day of the event's month: the expiring contract
--                   stops trading; from then on the nearest contract is the settling one
--   settling_contract  price_date >= expiry_date: futures_close is the contract this event
--                   settles on. Before it, futures_close is the expiring contract, and levels
--                   are not comparable (implied minus futures averaged +0.24 to +0.35 in May,
--                   October and November)
--   roll_window     price_date within the 5th-last to 3rd-last business days, when Stooq's
--                   continuous series switches contract: daily futures changes there mix two
--                   contracts, so lead-lag on daily changes leaves these days out
--   settlement_value  the futures price the event actually settled on (Kalshi
--                   expiration_value, silver.pm_market); NULL until the event settles
--   implied_error   implied_median - settlement_value: how far the market's expectation was
--                   from the real outcome, days_to_close days ahead
--   days_to_close   Eastern-time days from price_date to the event's close
-- Kalshi settles on the front-month futures price, not Henry Hub spot. NG futures expire on
-- the third-last business day of the month before delivery, so at month end the settling
-- contract is the one after the contract that is nearest for most of the month. How close
-- Stooq's daily close is to Kalshi's 5 PM ET settlement price is measured by the
-- ng_futures_kalshi_settlement check.
--
-- Safe to re-run: CREATE ... IF NOT EXISTS only, never DROP. The job rebuilds the rows.

CREATE TABLE IF NOT EXISTS gold.pm_implied_price (
    event_id TEXT NOT NULL,
    price_date DATE NOT NULL,
    close_date DATE NOT NULL,
    days_to_close INTEGER NOT NULL,
    n_strikes INTEGER NOT NULL,
    p_lowest_strike NUMERIC NOT NULL,
    p_highest_strike NUMERIC NOT NULL,
    n_crossings INTEGER NOT NULL,
    implied_median NUMERIC,
    futures_close NUMERIC,
    futures_date DATE,
    expiry_date DATE NOT NULL,
    settling_contract BOOLEAN NOT NULL,
    roll_window BOOLEAN NOT NULL,
    settlement_value NUMERIC,
    implied_error NUMERIC,
    built_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT pm_implied_price_pk PRIMARY KEY (event_id, price_date),
    CONSTRAINT pm_implied_price_days_ck CHECK (days_to_close >= 0),
    CONSTRAINT pm_implied_price_strikes_ck CHECK (n_strikes > 0),
    CONSTRAINT pm_implied_price_median_ck CHECK (implied_median > 0),
    CONSTRAINT pm_implied_price_crossings_ck CHECK (
        n_crossings >= 0 AND (implied_median IS NULL OR n_crossings = 1)
    )
);

-- Added 2026-11-30; for a table created before that (CREATE ... IF NOT EXISTS skips it). On
-- such a table these columns are nullable; the build fills them on every row.
ALTER TABLE gold.pm_implied_price ADD COLUMN IF NOT EXISTS expiry_date DATE;
ALTER TABLE gold.pm_implied_price ADD COLUMN IF NOT EXISTS settling_contract BOOLEAN;
ALTER TABLE gold.pm_implied_price ADD COLUMN IF NOT EXISTS roll_window BOOLEAN;

COMMENT ON TABLE gold.pm_implied_price IS
'Kalshi month-end gas price implied by the strike ladder, per day (Q4). Owner: Rohan.';
