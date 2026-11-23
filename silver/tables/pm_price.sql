-- silver.pm_price
-- Owner: Rohan. Built by silver/jobs/pm_clean.py. One row per market per day (Eastern time).
--   prob_yes      probability of "Yes" (or "Up" for up_down markets), 0..1
--   price_source  'trade_price'  a real trade (Polymarket history point, Kalshi candle close)
--                 'bid_ask_mid'  Kalshi day with quotes but no trade: (bid + ask) / 2
-- Several points on one day keep the last one. Kalshi days with neither a trade nor quotes
-- and empty Polymarket histories have no rows (counted by quality/pm_checks.py).
--
-- Safe to re-run: CREATE ... IF NOT EXISTS only, never DROP.

CREATE TABLE IF NOT EXISTS silver.pm_price (
    platform TEXT NOT NULL,
    market_id TEXT NOT NULL,
    price_date DATE NOT NULL,
    prob_yes NUMERIC NOT NULL,
    price_source TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT pm_price_pk PRIMARY KEY (platform, market_id, price_date),
    CONSTRAINT pm_price_market_fk FOREIGN KEY (platform, market_id)
    REFERENCES silver.pm_market (platform, market_id),
    CONSTRAINT pm_price_prob_ck CHECK (prob_yes BETWEEN 0 AND 1),
    CONSTRAINT pm_price_source_ck CHECK (price_source IN ('trade_price', 'bid_ask_mid'))
);

COMMENT ON TABLE silver.pm_price IS
'Daily probability per prediction market (Eastern-time date). Owner: Rohan.';
