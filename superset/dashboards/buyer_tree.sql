-- Refresh after analytics.buyer_activity_clean. Use a single transaction.
CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.buyer_tree AS
WITH snapshots AS (
    SELECT * FROM analytics.buyer_activity_clean WHERE has_previous_window
),
bounds AS (
    SELECT min(snapshot_date) AS first_day, max(snapshot_date) AS last_day
    FROM snapshots
),
-- A visitor belongs to the acquisition audience for every snapshot whose
-- current window contains their event and starts on/before their first purchase.
visits AS (
    SELECT user_id, (event_time AT TIME ZONE 'UTC')::date AS visit_day,
           bool_or(event_type = 'purchase') AS bought
    FROM analytics.events_clean
    WHERE user_id IS NOT NULL AND price > 0
    GROUP BY 1, 2
),
ordered_visits AS (
    SELECT user_id, visit_day,
           lead(visit_day) OVER user_days AS next_day,
           min(visit_day) FILTER (WHERE bought) OVER (PARTITION BY user_id) AS first_buy
    FROM visits
    WINDOW user_days AS (PARTITION BY user_id ORDER BY visit_day)
),
-- Stop counting a visit when a later visit takes over. Intervals for
-- the same user never overlap. PostgreSQL LEAST ignores null bounds.
intervals AS (
    SELECT greatest(visit_day + 1, first_day) AS day_in,
           least(visit_day + 28, next_day, first_buy + 28, last_day) AS day_out
    FROM ordered_visits CROSS JOIN bounds
    WHERE visit_day >= first_day - 28 AND visit_day < last_day
),
changes AS (
    SELECT edge.day, sum(edge.increment) AS delta
    FROM intervals
    CROSS JOIN LATERAL (VALUES (day_in, 1), (day_out + 1, -1)) AS edge(day, increment)
    WHERE day_in <= day_out
    GROUP BY 1
),
first_buyers AS (
    SELECT first_buy, count(*) AS users
    FROM ordered_visits
    WHERE visit_day = first_buy
    GROUP BY 1
),
audiences AS (
    SELECT s.*,
           sum(coalesce(c.delta, 0)) OVER (ORDER BY s.snapshot_date)::bigint AS prospects,
           (SELECT sum(f.users) FROM first_buyers f
            WHERE f.first_buy < s.snapshot_date - 28)::bigint - previous_buyers_28 AS dormant
    FROM snapshots s
    LEFT JOIN changes c ON c.day = s.snapshot_date
)
SELECT snapshot_date, to_char(snapshot_date, 'YYYY-MM-DD') AS snapshot_key,
       buyers_28, previous_buyers_28, first_observed_28, retained_28, reactivated_28,
       -skipped_28_negative AS lapsed, buyer_change_28, purchase_amount_28, amount_per_buyer_28,
       prospects, dormant,
       first_observed_28::numeric / nullif(prospects, 0) AS first_rate,
       retained_28::numeric / nullif(previous_buyers_28, 0) AS retention_rate,
       reactivated_28::numeric / nullif(dormant, 0) AS return_rate
FROM audiences
WITH NO DATA;

CREATE UNIQUE INDEX IF NOT EXISTS buyer_tree_date_idx ON analytics.buyer_tree (snapshot_date);
REFRESH MATERIALIZED VIEW analytics.buyer_tree;
ANALYZE analytics.buyer_tree;

DO $check$
BEGIN
    IF (SELECT count(*) FROM analytics.buyer_tree) <> 97 OR EXISTS (
        SELECT 1 FROM analytics.buyer_tree
        WHERE buyers_28 <> first_observed_28 + retained_28 + reactivated_28
           OR previous_buyers_28 <> retained_28 + lapsed
           OR buyer_change_28 <> first_observed_28 + reactivated_28 - lapsed
           OR prospects < first_observed_28 OR dormant < reactivated_28
           OR prospects IS NULL OR dormant IS NULL
    ) THEN
        RAISE EXCEPTION 'Invalid buyer tree counts';
    END IF;
END
$check$;
