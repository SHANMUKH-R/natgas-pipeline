-- silver -> gold.pm_forecast. Run by gold/jobs/pm_build.py ("gold." is swapped for a scratch
-- schema in test runs). Rows: every resolved market x horizon that had a price by then.
-- Horizons count back from the day the market actually closed (Polymarket touch markets can
-- close days early), and empty-book Kalshi midpoints (spread above 0.50) are not forecasts.

INSERT INTO gold.pm_forecast (
    platform, market_id, event_id, period_type, rule_type, direction, threshold, traded,
    volume, scheduled_close_date, close_date, closed_early, horizon_days, price_date,
    days_stale, first_point, prob_yes, price_source, outcome, brier
)
WITH resolved AS (
    SELECT
        m.platform,
        m.market_id,
        m.event_id,
        e.period_type,
        m.rule_type,
        m.direction,
        m.threshold,
        m.traded,
        m.volume,
        (m.period_end AT TIME ZONE 'America/New_York')::DATE AS scheduled_close_date,
        LEAST(
            (m.period_end AT TIME ZONE 'America/New_York')::DATE,
            (m.closed_time AT TIME ZONE 'America/New_York')::DATE
        ) AS close_date,
        CASE WHEN m.resolved_yes THEN 1 ELSE 0 END AS outcome
    FROM silver.pm_market AS m
    INNER JOIN silver.pm_event AS e
        ON m.platform = e.platform AND m.event_id = e.event_id
    WHERE m.resolved_yes IS NOT NULL AND m.period_end IS NOT NULL
),

first_prices AS (
    SELECT
        platform,
        market_id,
        MIN(price_date) AS first_date
    FROM silver.pm_price
    GROUP BY platform, market_id
),

horizons AS (
    SELECT UNNEST(ARRAY[1, 3, 7, 14]) AS horizon_days
)

SELECT
    r.platform,
    r.market_id,
    r.event_id,
    r.period_type,
    r.rule_type,
    r.direction,
    r.threshold,
    r.traded,
    r.volume,
    r.scheduled_close_date,
    r.close_date,
    r.close_date < r.scheduled_close_date AS closed_early,
    h.horizon_days,
    p.price_date,
    (r.close_date - h.horizon_days) - p.price_date AS days_stale,
    p.price_date = f.first_date AS first_point,
    p.prob_yes,
    p.price_source,
    r.outcome,
    (p.prob_yes - r.outcome) ^ 2 AS brier
FROM resolved AS r
CROSS JOIN horizons AS h
INNER JOIN first_prices AS f
    ON r.platform = f.platform AND r.market_id = f.market_id
INNER JOIN LATERAL (
    SELECT
        pp.price_date,
        pp.prob_yes,
        pp.price_source
    FROM silver.pm_price AS pp
    WHERE
        pp.platform = r.platform
        AND pp.market_id = r.market_id
        AND pp.price_date <= r.close_date - h.horizon_days
        AND (pp.bid_ask_spread IS NULL OR pp.bid_ask_spread <= 0.5)
    ORDER BY pp.price_date DESC
    LIMIT 1
) AS p ON TRUE;
