-- gold.pm_implied_price
-- Owner: Rohan. Built by gold/jobs/pm_build.py from silver.pm_market, pm_price and
-- silver.stooq_ng_futures_daily.
-- One row per Kalshi monthly event per day: the gas price the market expected at month end.
-- Each Kalshi event is a ladder of "close above $X" markets, so P(above X) falls as X rises.
--   implied_median  the price where P(above) crosses 0.50, linearly interpolated between the
--                   two strikes around the crossing; NULL if the ladder never crosses 0.50
--   n_strikes       strikes priced that day; p_lowest_strike / p_highest_strike show whether
--                   the ladder covers the whole distribution
--   futures_close   front-month NYMEX futures close on price_date (last trading day on or
--                   before it): the price Kalshi settles on
--   futures_date    the trading day futures_close is from
--   settlement_value  the futures price the event actually settled on (Kalshi
--                   expiration_value, silver.pm_market); NULL until the event settles
--   implied_error   implied_median - settlement_value: how far the market's expectation was
--                   from the real outcome, days_to_close days ahead
--   days_to_close   Eastern-time days from price_date to the event's close
-- Kalshi settles on the front-month futures price, not Henry Hub spot, so futures is the
-- price to compare with. Stooq's daily close vs Kalshi's 5 PM ET settlement price is measured by
-- the ng_futures_kalshi_settlement check.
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
    implied_median NUMERIC,
    futures_close NUMERIC,
    futures_date DATE,
    settlement_value NUMERIC,
    implied_error NUMERIC,
    built_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT pm_implied_price_pk PRIMARY KEY (event_id, price_date),
    CONSTRAINT pm_implied_price_days_ck CHECK (days_to_close >= 0),
    CONSTRAINT pm_implied_price_strikes_ck CHECK (n_strikes > 0),
    CONSTRAINT pm_implied_price_median_ck CHECK (implied_median > 0)
);

COMMENT ON TABLE gold.pm_implied_price IS
'Kalshi month-end gas price implied by the strike ladder, per day (Q4). Owner: Rohan.';
