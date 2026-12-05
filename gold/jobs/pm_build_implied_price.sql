-- silver -> gold.pm_implied_price. Run by gold/jobs/pm_build.py ("gold." is swapped for a
-- scratch schema in test runs). Kalshi "close above $X" ladders only.

INSERT INTO gold.pm_implied_price (
    event_id, price_date, close_date, days_to_close, n_strikes, p_lowest_strike,
    p_highest_strike, n_crossings, implied_median, futures_close, futures_date, expiry_date,
    settling_contract, roll_window, settlement_value, implied_error
)
WITH points AS (
    SELECT
        m.event_id,
        p.price_date,
        m.threshold,
        p.prob_yes,
        (e.period_end AT TIME ZONE 'America/New_York')::DATE AS close_date
    FROM silver.pm_price AS p
    INNER JOIN silver.pm_market AS m
        ON p.platform = m.platform AND p.market_id = m.market_id
    INNER JOIN silver.pm_event AS e
        ON m.platform = e.platform AND m.event_id = e.event_id
    WHERE
        m.platform = 'kalshi'
        AND m.rule_type = 'close_above'
        -- an empty order book (spread above 0.50) gives a midpoint near 0.50 that is not a
        -- forecast and fakes extra 0.50 crossings (PM-24, PM-25)
        AND (p.bid_ask_spread IS NULL OR p.bid_ask_spread <= 0.5)
),

cme_holidays AS (
    -- CME Group holidays with no NYMEX settlement, 2026 (CME holiday calendar)
    SELECT h.holiday::DATE AS holiday
    FROM (
        VALUES
        ('2026-01-01'), ('2026-01-19'), ('2026-02-16'), ('2026-04-03'), ('2026-05-25'),
        ('2026-06-19'), ('2026-07-03'), ('2026-09-07'), ('2026-11-26'), ('2026-12-25')
    ) AS h (holiday)
),

event_months AS (
    SELECT DISTINCT
        event_id,
        close_date
    FROM points
),

business_days AS (
    -- business days of the event's month, numbered from the last one
    SELECT
        em.event_id,
        g.day::DATE AS business_day,
        ROW_NUMBER() OVER (PARTITION BY em.event_id ORDER BY g.day DESC) AS from_end
    FROM event_months AS em
    CROSS JOIN
        LATERAL GENERATE_SERIES(
            DATE_TRUNC('month', em.close_date),
            DATE_TRUNC('month', em.close_date) + INTERVAL '1 month' - INTERVAL '1 day',
            INTERVAL '1 day'
        ) AS g (day)
    WHERE
        EXTRACT(ISODOW FROM g.day) < 6
        AND g.day::DATE NOT IN (SELECT ch.holiday FROM cme_holidays AS ch)
),

expiries AS (
    -- the contract expiring this month stops trading on the third-last business day; from
    -- then on the nearest contract is the one the month-end event settles on. Stooq's
    -- continuous series switches one or two trading days before that (FUT-7)
    SELECT
        event_id,
        MAX(business_day) FILTER (WHERE from_end = 3) AS expiry_date,
        MAX(business_day) FILTER (WHERE from_end = 5) AS roll_start
    FROM business_days
    GROUP BY event_id
),

ladder AS (
    SELECT
        event_id,
        price_date,
        close_date,
        threshold,
        prob_yes,
        LEAD(threshold) OVER w AS next_threshold,
        LEAD(prob_yes) OVER w AS next_prob,
        COUNT(*) OVER (PARTITION BY event_id, price_date) AS n_strikes,
        FIRST_VALUE(prob_yes) OVER w AS p_lowest_strike,
        FIRST_VALUE(prob_yes) OVER (
            PARTITION BY event_id, price_date ORDER BY threshold DESC
        ) AS p_highest_strike
    FROM points
    WINDOW w AS (PARTITION BY event_id, price_date ORDER BY threshold)
),

days AS (
    SELECT DISTINCT
        event_id,
        price_date,
        close_date,
        n_strikes,
        p_lowest_strike,
        p_highest_strike
    FROM ladder
),

settlements AS (
    SELECT
        event_id,
        MAX(settlement_value) AS settlement_value
    FROM silver.pm_market
    WHERE platform = 'kalshi'
    GROUP BY event_id
),

crossings AS (
    -- strikes where P(above) drops from >= 0.50 to < 0.50 at the next strike; a clean ladder
    -- has exactly one. Empty-book bid/ask midpoints (about 0.495 to 0.505) can add more.
    SELECT
        event_id,
        price_date,
        COUNT(*) AS n_crossings,
        MIN(
            threshold
            + (prob_yes - 0.5) / (prob_yes - next_prob) * (next_threshold - threshold)
        ) AS crossing_price
    FROM ladder
    WHERE prob_yes >= 0.5 AND next_prob < 0.5
    GROUP BY event_id, price_date
)


SELECT
    d.event_id,
    d.price_date,
    d.close_date,
    d.close_date - d.price_date AS days_to_close,
    d.n_strikes,
    d.p_lowest_strike,
    d.p_highest_strike,
    COALESCE(c.n_crossings, 0) AS n_crossings,
    CASE WHEN c.n_crossings = 1 THEN c.crossing_price END AS implied_median,
    f.close_price AS futures_close,
    f.trade_date AS futures_date,
    x.expiry_date,
    d.price_date >= x.expiry_date AS settling_contract,
    d.price_date BETWEEN x.roll_start AND x.expiry_date AS roll_window,
    sv.settlement_value,
    CASE WHEN c.n_crossings = 1 THEN c.crossing_price - sv.settlement_value END
        AS implied_error
FROM days AS d
LEFT JOIN crossings AS c
    ON d.event_id = c.event_id AND d.price_date = c.price_date
LEFT JOIN settlements AS sv
    ON d.event_id = sv.event_id
INNER JOIN expiries AS x
    ON d.event_id = x.event_id
LEFT JOIN LATERAL (
    SELECT
        y.close_price,
        y.trade_date
    FROM silver.stooq_ng_futures_daily AS y
    WHERE y.trade_date <= d.price_date
    ORDER BY y.trade_date DESC
    LIMIT 1
) AS f ON TRUE
WHERE d.price_date <= d.close_date;
