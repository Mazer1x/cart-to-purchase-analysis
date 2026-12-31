CREATE SCHEMA IF NOT EXISTS analytics;

CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.buyer_activity_clean AS
WITH
-- The source consists of five complete calendar-month exports.
coverage AS (
    SELECT DATE '2019-10-01' AS start_date, DATE '2020-03-01' AS end_date
),
positive_purchases AS (
    SELECT e.event_time, e.user_id, e.price
    FROM analytics.events_clean AS e
    CROSS JOIN coverage AS c
    WHERE e.event_type = 'purchase' AND e.price > 0 AND e.user_id IS NOT NULL
      AND e.event_time >= (c.start_date::timestamp AT TIME ZONE 'UTC')
      AND e.event_time < (c.end_date::timestamp AT TIME ZONE 'UTC')
),
user_purchase_days AS (
    SELECT user_id, (event_time AT TIME ZONE 'UTC')::date AS purchase_date, sum(price) AS amount
    FROM positive_purchases
    GROUP BY 1, 2
),
buyer_first_dates AS (
    SELECT user_id, min(purchase_date) AS first_purchase_date
    FROM user_purchase_days
    GROUP BY user_id
),
daily_buyers AS (
    SELECT p.purchase_date + offsets.days AS snapshot_date, p.user_id,
           bool_or(offsets.days <= 7) AS in_last_7,
           bool_or(offsets.days <= 28) AS in_current,
           bool_or(offsets.days > 28) AS in_previous,
           sum(p.amount) FILTER (WHERE offsets.days <= 28) AS current_amount
    FROM user_purchase_days AS p
    CROSS JOIN coverage AS c
    CROSS JOIN LATERAL generate_series(1, least(56, c.end_date - p.purchase_date)) AS offsets(days)
    WHERE p.purchase_date + offsets.days >= c.start_date + 28
    GROUP BY 1, 2
),
totals AS (
    SELECT d.snapshot_date,
           count(*) FILTER (WHERE d.in_last_7) AS buyers_7,
           count(*) FILTER (WHERE d.in_current) AS buyers_28,
           count(*) FILTER (WHERE d.in_previous) AS previous_buyers_28,
           count(*) FILTER (
               WHERE d.in_current AND f.first_purchase_date >= d.snapshot_date - 28
           ) AS first_observed_28,
           count(*) FILTER (WHERE d.in_current AND d.in_previous) AS retained_28,
           count(*) FILTER (
               WHERE d.in_current AND NOT d.in_previous
                 AND f.first_purchase_date < d.snapshot_date - 56
           ) AS reactivated_28,
           count(*) FILTER (WHERE d.in_previous AND NOT d.in_current) AS skipped_28,
           coalesce(sum(d.current_amount), 0) AS purchase_amount_28
    FROM daily_buyers AS d
    JOIN buyer_first_dates AS f USING (user_id)
    GROUP BY 1
)
SELECT t.snapshot_date, t.buyers_7, t.buyers_28, t.first_observed_28,
       t.purchase_amount_28, round(t.purchase_amount_28 / nullif(t.buyers_28, 0), 2) AS amount_per_buyer_28,
       CASE WHEN t.snapshot_date >= c.start_date + 56 THEN t.previous_buyers_28 END AS previous_buyers_28,
       CASE WHEN t.snapshot_date >= c.start_date + 56 THEN t.retained_28 END AS retained_28,
       CASE WHEN t.snapshot_date >= c.start_date + 56 THEN t.reactivated_28 END AS reactivated_28,
       CASE WHEN t.snapshot_date >= c.start_date + 56 THEN -t.skipped_28 END AS skipped_28_negative,
       CASE WHEN t.snapshot_date >= c.start_date + 56 THEN t.buyers_28 - t.previous_buyers_28 END AS buyer_change_28,
       t.snapshot_date = c.end_date AS latest_snapshot,
       t.snapshot_date >= c.start_date + 56 AS has_previous_window
FROM totals AS t
CROSS JOIN coverage AS c
WITH NO DATA;

CREATE UNIQUE INDEX IF NOT EXISTS buyer_activity_clean_snapshot_idx
    ON analytics.buyer_activity_clean (snapshot_date);
REFRESH MATERIALIZED VIEW analytics.buyer_activity_clean;
