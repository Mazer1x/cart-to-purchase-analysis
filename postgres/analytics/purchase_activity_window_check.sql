-- Rebuild the 13 full weekly blocks used in the NSM window comparison.
BEGIN READ ONLY;
SET LOCAL TIME ZONE 'UTC';
SET LOCAL statement_timeout = '2min';
SET LOCAL jit = off;
SET LOCAL work_mem = '48MB';

WITH purchase_days AS (
    SELECT DISTINCT user_id, event_time::date AS purchase_day
    FROM analytics.events_clean
    WHERE event_type = 'purchase' AND price > 0 AND user_id IS NOT NULL
      AND event_time < TIMESTAMPTZ '2020-02-11 00:00:00+00'
),
purchase_intervals AS (
    SELECT purchase_day,
           lead(purchase_day) OVER (PARTITION BY user_id ORDER BY purchase_day) AS next_purchase
    FROM purchase_days
),
-- At D a prior purchase qualifies as history only if its day is strictly
-- before D. A next purchase on D qualifies for either future horizon.
recency AS (
    SELECT (day_at::date - DATE '2019-10-30') / 7 AS block,
           least(day_at::date - purchase_day, 29) AS age,
           least(coalesce(next_purchase - day_at::date, 14), 14) AS wait,
           count(*) AS user_days
    FROM purchase_intervals
    CROSS JOIN LATERAL generate_series(
        greatest(purchase_day + 1, DATE '2019-10-30')::timestamp,
        least(coalesce(next_purchase, DATE '2020-01-28'), DATE '2020-01-28')::timestamp,
        interval '1 day'
    ) AS dates(day_at)
    GROUP BY 1, 2, 3
),
block_counts AS (
    SELECT block, h AS horizon_days, w AS window_days,
           sum(user_days) FILTER (WHERE wait < h AND age <= w) AS tp,
           sum(user_days) FILTER (WHERE wait >= h AND age <= w) AS fp,
           sum(user_days) FILTER (WHERE wait < h) AS positives,
           sum(user_days) FILTER (WHERE wait >= h) AS negatives
    FROM recency
    CROSS JOIN (VALUES (7), (14)) AS horizons(h)
    CROSS JOIN (VALUES (7), (14), (21), (28)) AS windows(w)
    GROUP BY 1, 2, 3
),
scores AS (
    SELECT block, horizon_days, window_days,
           coalesce(tp,0) / nullif(positives,0) - coalesce(fp,0) / nullif(negatives,0) AS youden_j
    FROM block_counts
),
benchmarks AS (
    SELECT *, max(youden_j) OVER (PARTITION BY block, horizon_days) AS max_j
    FROM scores
)
SELECT horizon_days, window_days,
       count(*) AS weekly_blocks, round(avg(youden_j), 8) AS mean_youden_j,
       count(*) FILTER (WHERE youden_j = max_j) AS wins,
       count(*) FILTER (WHERE max_j > 0 AND youden_j >= 0.95 * max_j) AS within_95pct_blocks
FROM benchmarks
GROUP BY horizon_days, window_days
ORDER BY horizon_days, window_days;
ROLLBACK;
