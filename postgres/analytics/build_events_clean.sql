-- Run with psql --single-transaction --set=ON_ERROR_STOP=1.
CREATE SCHEMA IF NOT EXISTS analytics;
CREATE TABLE analytics.events_clean (LIKE public.events);
SET LOCAL TIME ZONE 'UTC';
SET LOCAL work_mem = '128MB';
SET LOCAL jit = off;
SET LOCAL enable_hashagg = off;
SET LOCAL enable_nestloop = off;
SET LOCAL enable_mergejoin = off;

DO $build$
DECLARE
    month_start date;
    month_end date;
    flagged_count bigint;
    inserted_rows bigint;
BEGIN
    FOR month_start IN
        SELECT generate_series(
            date_trunc('month', min(event_time)),
            date_trunc('month', max(event_time)),
            interval '1 month'
        )::date
        FROM public.events
    LOOP
        month_end := (month_start + interval '1 month')::date;

        CREATE TEMP TABLE flagged_cart_sessions ON COMMIT DROP AS
        SELECT user_id, user_session
        FROM public.events
        WHERE event_time >= month_start AND event_time < month_end
          AND user_id IS NOT NULL AND user_session IS NOT NULL
        GROUP BY user_id, user_session
        HAVING count(*) = 4
           AND count(*) FILTER (WHERE event_type = 'view') = 1
           AND count(*) FILTER (WHERE event_type = 'cart') = 3
           AND min(product_id) = max(product_id);

        SELECT count(*) INTO flagged_count FROM flagged_cart_sessions;
        ANALYZE flagged_cart_sessions;

        INSERT INTO analytics.events_clean (
            event_time, event_type, product_id, category_id, category_code,
            brand, price, user_id, user_session
        )
        SELECT DISTINCT e.event_time, e.event_type, e.product_id, e.category_id,
               e.category_code, e.brand, e.price, e.user_id, e.user_session
        FROM public.events AS e
        WHERE e.event_time >= month_start AND e.event_time < month_end
          AND e.price > 0
          AND NOT EXISTS (
              SELECT 1
              FROM flagged_cart_sessions AS f
              WHERE f.user_id = e.user_id AND f.user_session = e.user_session
          );

        GET DIAGNOSTICS inserted_rows = ROW_COUNT;
        RAISE NOTICE 'month=% flagged_sessions=% clean_rows=%',
            month_start, flagged_count, inserted_rows;
        DROP TABLE flagged_cart_sessions;
    END LOOP;
END
$build$;

ALTER TABLE analytics.events_clean
    ALTER COLUMN price SET NOT NULL,
    ADD CONSTRAINT events_clean_positive_price CHECK (price > 0);

CREATE INDEX events_clean_event_time_idx ON analytics.events_clean (event_time);
CREATE INDEX events_clean_type_time_idx ON analytics.events_clean (event_type, event_time);
ANALYZE analytics.events_clean;

COMMENT ON TABLE analytics.events_clean IS
    'Positive prices, 1-view/3-cart raw session pattern excluded per UTC source month, exact duplicates removed across all nine source fields.';
