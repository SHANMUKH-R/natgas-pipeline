-- silver.pm_event
-- Owner: Rohan. Built by silver/jobs/pm_clean.py from the latest stored version of each
-- MongoDB document in database bronze (kalshi_events_raw, polymarket_search_raw).
--
-- One row per prediction-market event (a question family, e.g. "What will Natural Gas (NG)
-- hit in May 2026?"). Natural gas events only; an event repeated across search pages is kept
-- once.
--   period_type  'day' (Polymarket daily Up/Down), 'week' or 'month'
--   volume       total traded volume as the platform reports it (contracts or USD)
--
-- Safe to re-run: CREATE ... IF NOT EXISTS only, never DROP.

CREATE TABLE IF NOT EXISTS silver.pm_event (
    platform TEXT NOT NULL,
    event_id TEXT NOT NULL,
    event_ref TEXT,
    title TEXT NOT NULL,
    period_type TEXT NOT NULL,
    period_start TIMESTAMPTZ,
    period_end TIMESTAMPTZ,
    closed BOOLEAN NOT NULL,
    volume NUMERIC,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT pm_event_pk PRIMARY KEY (platform, event_id),
    CONSTRAINT pm_event_platform_ck CHECK (platform IN ('kalshi', 'polymarket')),
    CONSTRAINT pm_event_period_type_ck CHECK (period_type IN ('day', 'week', 'month'))
);

COMMENT ON TABLE silver.pm_event IS
'Kalshi + Polymarket natural gas events (question families). Owner: Rohan.';
