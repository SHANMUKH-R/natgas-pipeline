-- gold.pm_forecast
-- Owner: Rohan. Built by gold/jobs/pm_build.py from silver.pm_event, pm_market and pm_price.
-- One row per resolved market per forecast horizon: what the market said horizon_days before
-- it closed, next to what happened. Serves Question 4 (how accurate were the odds?).
--   close_date      Eastern-time date the market closed (rules are written in Eastern time)
--   horizon_days    1, 3, 7 or 14 days before close_date
--   price_date      last daily price on or before close_date - horizon_days
--   days_stale      (close_date - horizon_days) - price_date; 0 = priced that very day
--   first_point     TRUE when this is the market's first daily price (Polymarket histories
--                   often start at a 0.50 placeholder before anyone trades)
--   outcome         1 if the market resolved Yes (or Up), else 0
--   brier           (prob_yes - outcome)^2, 0 = perfect, 0.25 = a coin flip on a 50/50 market
-- A horizon with no price on or before it (the market was not open yet) has no row.
--
-- Safe to re-run: CREATE ... IF NOT EXISTS only, never DROP. The job rebuilds the rows.

CREATE TABLE IF NOT EXISTS gold.pm_forecast (
    platform TEXT NOT NULL,
    market_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    period_type TEXT NOT NULL,
    rule_type TEXT NOT NULL,
    direction TEXT,
    threshold NUMERIC,
    traded BOOLEAN NOT NULL,
    volume NUMERIC,
    close_date DATE NOT NULL,
    horizon_days INTEGER NOT NULL,
    price_date DATE NOT NULL,
    days_stale INTEGER NOT NULL,
    first_point BOOLEAN NOT NULL,
    prob_yes NUMERIC NOT NULL,
    price_source TEXT NOT NULL,
    outcome INTEGER NOT NULL,
    brier NUMERIC NOT NULL,
    built_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT pm_forecast_pk PRIMARY KEY (platform, market_id, horizon_days),
    CONSTRAINT pm_forecast_horizon_ck CHECK (horizon_days IN (1, 3, 7, 14)),
    CONSTRAINT pm_forecast_stale_ck CHECK (days_stale >= 0),
    CONSTRAINT pm_forecast_prob_ck CHECK (prob_yes BETWEEN 0 AND 1),
    CONSTRAINT pm_forecast_outcome_ck CHECK (outcome IN (0, 1)),
    CONSTRAINT pm_forecast_brier_ck CHECK (brier BETWEEN 0 AND 1)
);

COMMENT ON TABLE gold.pm_forecast IS
'Prediction-market forecast at 1/3/7/14 days before close vs the result (Q4). Owner: Rohan.';
