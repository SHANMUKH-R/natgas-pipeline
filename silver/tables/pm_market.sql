-- silver.pm_market
-- Owner: Rohan. Built by silver/jobs/pm_clean.py. One row per market (one price level or
-- one daily direction bet inside an event).
--   threshold     price level in USD/MMBtu: Kalshi floor_strike; Polymarket parsed from the
--                 question text ("hit (HIGH) $3.90"); NULL for daily Up/Down markets
--   direction     'high' / 'low' (Polymarket touch), 'above' (Kalshi), 'up' (Up/Down)
--   rule_type     'touch'        Polymarket: any 1-minute high/low reaches the level
--                 'close_above'  Kalshi: front-month close above the level at 5 PM ET
--                 'up_down'      Polymarket daily: close higher than the previous close
--                 Markets settle on front-month FUTURES, not Henry Hub spot.
--   resolved_yes  TRUE / FALSE once settled; NULL while open or when the result is unclear
--   traded        volume > 0
--
-- Safe to re-run: CREATE ... IF NOT EXISTS only, never DROP.

CREATE TABLE IF NOT EXISTS silver.pm_market (
    platform TEXT NOT NULL,
    market_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    question TEXT,
    threshold NUMERIC,
    direction TEXT,
    rule_type TEXT NOT NULL,
    period_start TIMESTAMPTZ,
    period_end TIMESTAMPTZ,
    resolved_yes BOOLEAN,
    volume NUMERIC,
    traded BOOLEAN NOT NULL,
    yes_token_id TEXT,
    rules_text TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT pm_market_pk PRIMARY KEY (platform, market_id),
    CONSTRAINT pm_market_event_fk FOREIGN KEY (platform, event_id)
    REFERENCES silver.pm_event (platform, event_id),
    CONSTRAINT pm_market_threshold_ck CHECK (threshold > 0),
    CONSTRAINT pm_market_direction_ck CHECK (direction IN ('high', 'low', 'above', 'up')),
    CONSTRAINT pm_market_rule_type_ck CHECK (rule_type IN ('touch', 'close_above', 'up_down')),
    CONSTRAINT pm_market_threshold_rule_ck
    CHECK ((rule_type = 'up_down') = (threshold IS NULL))
);

COMMENT ON TABLE silver.pm_market IS
'Kalshi + Polymarket natural gas markets with parsed threshold, direction and rule. Owner: Rohan.';
