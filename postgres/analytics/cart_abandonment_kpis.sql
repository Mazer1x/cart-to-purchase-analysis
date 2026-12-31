-- Run with psql --csv -q -v ON_ERROR_STOP=1. All intermediate tables are temporary.
BEGIN;
SET LOCAL TIME ZONE 'UTC';
SET LOCAL statement_timeout = '4min';
SET LOCAL work_mem = '48MB';
SET LOCAL enable_nestloop = off;
SET LOCAL jit = off;

-- Use the raw month to identify the flagged pattern. A price filter here
-- would shift t0 for users whose first eligible cart is logged at zero.
CREATE TEMP TABLE carts AS
SELECT user_id, user_session, product_id, event_time,
       date_trunc('month', event_time) AS event_month
FROM public.events
WHERE event_type = 'cart' AND user_id IS NOT NULL AND user_session IS NOT NULL;

CREATE TEMP TABLE flagged_sessions AS
WITH possible AS (
    SELECT user_id, user_session, event_month, min(product_id) AS product_id
    FROM carts
    GROUP BY user_id, user_session, event_month
    HAVING count(*) = 3 AND min(product_id) = max(product_id)
)
SELECT p.user_id, p.user_session, p.event_month
FROM possible p
JOIN public.events e
  ON e.user_id = p.user_id AND e.user_session = p.user_session
 AND date_trunc('month', e.event_time) = p.event_month
GROUP BY p.user_id, p.user_session, p.event_month, p.product_id
HAVING count(*) = 4
   AND count(*) FILTER (WHERE e.event_type = 'view' AND e.product_id = p.product_id) = 1;

ANALYZE flagged_sessions;

-- Original cart timestamp is observed to the second. Resolve ties by
-- session ID and SKU for reproducibility, and expose ambiguous sessions.
CREATE TEMP TABLE first_carts AS
WITH available AS MATERIALIZED (
    SELECT c.*
    FROM carts c
    WHERE NOT EXISTS (
        SELECT 1
        FROM flagged_sessions f
        WHERE f.user_id = c.user_id AND f.user_session = c.user_session
          AND f.event_month = c.event_month
    )
),
earliest AS (
    SELECT user_id, min(event_time) AS t0
    FROM available
    GROUP BY user_id
)
SELECT DISTINCT ON (a.user_id)
       a.user_id, a.event_time AS t0, a.user_session AS first_session,
       a.product_id AS first_product,
       min(a.user_session::text) OVER (PARTITION BY a.user_id)
       <> max(a.user_session::text) OVER (PARTITION BY a.user_id) AS multiple_sessions_at_t0
FROM available a
JOIN earliest e ON e.user_id = a.user_id AND e.t0 = a.event_time
ORDER BY a.user_id, a.user_session, a.product_id;

CREATE TEMP TABLE cohort AS
SELECT f.*, date_trunc('month', t0)::date AS month
FROM first_carts f
WHERE t0 + interval '168 hours' <= (SELECT max(event_time) FROM public.events);

CREATE UNIQUE INDEX ON cohort (user_id);
ANALYZE cohort;

-- Keep the source columns when grouping, so exact duplicates can be
-- distinguished from different cart or purchase actions at the same second.
CREATE TEMP TABLE purchases_in_window AS
SELECT p.*, count(*) AS copies
FROM public.events p
JOIN cohort c ON c.user_id = p.user_id
WHERE p.event_type = 'purchase'
  AND p.event_time >= c.t0 AND p.event_time < c.t0 + interval '168 hours'
GROUP BY p.event_time, p.event_type, p.product_id, p.category_id, p.category_code,
         p.brand, p.price, p.user_id, p.user_session;

CREATE TEMP TABLE buyer_outcomes AS
SELECT p.user_id,
       bool_or(p.event_time < c.t0 + interval '24 hours')
           FILTER (WHERE p.price > 0 AND p.user_session IS NOT NULL) AS purchase_24h,
       bool_or(p.user_session = c.first_session)
           FILTER (WHERE p.price > 0 AND p.user_session IS NOT NULL) AS purchase_first_session,
       bool_or(p.product_id = c.first_product)
           FILTER (WHERE p.price > 0 AND p.user_session IS NOT NULL) AS purchase_first_product_7d,
       bool_or(p.product_id = c.first_product AND p.event_time < c.t0 + interval '24 hours')
           FILTER (WHERE p.price > 0 AND p.user_session IS NOT NULL) AS purchase_first_product_24h,
       bool_or(p.event_time = c.t0)
           FILTER (WHERE p.price > 0 AND p.user_session IS NOT NULL) AS purchase_at_t0,
       min(p.event_time) FILTER (WHERE p.price > 0 AND p.user_session IS NOT NULL) AS first_purchase,
       sum(p.price) FILTER (WHERE p.price > 0 AND p.user_session IS NOT NULL) AS amount_7d,
       sum(p.copies - 1) FILTER (WHERE p.price > 0 AND p.user_session IS NOT NULL) AS duplicate_purchase_rows,
       sum((p.copies - 1) * p.price)
           FILTER (WHERE p.price > 0 AND p.user_session IS NOT NULL) AS duplicate_purchase_amount,
       sum(p.copies) FILTER (WHERE p.price IS NULL OR p.price <= 0) AS excluded_nonpositive_or_missing_price,
       sum(p.copies) FILTER (WHERE p.price > 0 AND p.user_session IS NULL) AS excluded_missing_session,
       bool_or(p.price > 0) AS bought_with_or_without_session,
       sum(p.price) FILTER (WHERE p.price > 0 AND p.user_session IS NULL) AS amount_without_session
FROM purchases_in_window p
JOIN cohort c USING (user_id)
GROUP BY p.user_id;

CREATE TEMP TABLE purchase_history AS
SELECT p.user_id, min(p.event_time) AS earliest_purchase
FROM analytics.events_clean p
WHERE p.event_type = 'purchase' AND p.user_id IS NOT NULL
GROUP BY p.user_id;

WITH person AS (
    SELECT c.*, o.purchase_24h, o.purchase_first_session,
           o.purchase_first_product_7d, o.purchase_first_product_24h,
           o.purchase_at_t0, o.first_purchase, o.amount_7d, o.duplicate_purchase_rows,
           o.duplicate_purchase_amount, o.excluded_nonpositive_or_missing_price,
           o.excluded_missing_session, o.bought_with_or_without_session,
           o.amount_without_session, h.earliest_purchase < c.t0 AS prior_purchase
    FROM cohort c
    LEFT JOIN buyer_outcomes o USING (user_id)
    LEFT JOIN purchase_history h ON h.user_id = c.user_id
), rows_for_summary AS (
    SELECT 'all' AS scope, 'all' AS segment, p.* FROM person p
    UNION ALL
    SELECT 'month', to_char(p.month, 'YYYY-MM'), p.* FROM person p
    UNION ALL
    SELECT 'history', CASE WHEN p.prior_purchase THEN 'prior_purchase' ELSE 'no_observed_prior_purchase' END, p.*
    FROM person p
),
aggregated AS (
    SELECT scope, segment, count(*) AS users,
           count(*) FILTER (WHERE purchase_24h) AS buyers_24h,
           count(first_purchase) AS buyers_7d,
           count(*) FILTER (WHERE purchase_first_session) AS original_session_7d,
           count(*) FILTER (WHERE first_purchase IS NOT NULL AND NOT purchase_first_session) AS later_session_only_7d,
           count(*) FILTER (WHERE first_purchase IS NULL) AS no_purchase_7d,
           count(*) FILTER (WHERE purchase_first_product_24h) AS same_product_24h,
           count(*) FILTER (WHERE purchase_first_product_7d) AS same_product_7d,
           sum(coalesce(amount_7d, 0)) AS purchase_amount_7d,
           (
               percentile_cont(0.5) WITHIN GROUP (
                   ORDER BY extract(epoch FROM first_purchase - t0)
               ) FILTER (WHERE first_purchase IS NOT NULL)
           )::numeric AS median_seconds_to_purchase,
           count(*) FILTER (WHERE purchase_at_t0) AS buyers_with_purchase_at_t0,
           count(*) FILTER (WHERE multiple_sessions_at_t0) AS users_with_multiple_sessions_at_t0,
           coalesce(sum(duplicate_purchase_rows), 0) AS duplicate_purchase_rows,
           coalesce(sum(duplicate_purchase_amount), 0) AS duplicate_purchase_amount,
           coalesce(sum(excluded_nonpositive_or_missing_price), 0) AS excluded_purchase_rows_price,
           coalesce(sum(excluded_missing_session), 0) AS excluded_purchase_rows_session,
           count(*) FILTER (WHERE bought_with_or_without_session AND first_purchase IS NULL) AS buyers_added_if_session_optional,
           coalesce(sum(amount_without_session), 0) AS purchase_amount_added_if_session_optional
    FROM rows_for_summary
    GROUP BY scope, segment
)
SELECT scope, segment, users,
       buyers_24h, round(100.0 * buyers_24h / users, 4) AS conversion_24h_pct,
       buyers_7d, round(100.0 * buyers_7d / users, 4) AS conversion_7d_pct,
       buyers_7d - buyers_24h AS extra_buyers_after_24h,
       original_session_7d, later_session_only_7d, no_purchase_7d,
       same_product_24h, same_product_7d,
       round(100.0 * same_product_7d / users, 4) AS same_product_7d_pct,
       purchase_amount_7d, round(purchase_amount_7d / users, 4) AS rpu_7d,
       median_seconds_to_purchase, buyers_with_purchase_at_t0,
       users_with_multiple_sessions_at_t0, duplicate_purchase_rows,
       duplicate_purchase_amount, excluded_purchase_rows_price, excluded_purchase_rows_session,
       buyers_added_if_session_optional, purchase_amount_added_if_session_optional,
       CASE WHEN scope = 'all' THEN (SELECT count(*) FROM first_carts) END AS candidate_users_before_full_window,
       CASE WHEN scope = 'all' THEN (SELECT count(*) FROM flagged_sessions) END AS flagged_sessions,
       CASE WHEN scope = 'all' THEN (SELECT max(event_time) FROM public.events) END AS observed_through_utc
FROM aggregated
ORDER BY CASE scope WHEN 'all' THEN 0 WHEN 'month' THEN 1 ELSE 2 END, segment;

ROLLBACK;
