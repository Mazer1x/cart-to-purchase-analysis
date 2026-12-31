#!/usr/bin/env bash
set -Eeuo pipefail

psql --set=ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" <<'SQL'
CREATE TABLE IF NOT EXISTS events (
    event_time     TIMESTAMPTZ NOT NULL,
    event_type     TEXT NOT NULL,
    product_id     BIGINT NOT NULL,
    category_id    BIGINT,
    category_code  TEXT,
    brand          TEXT,
    price          NUMERIC(12, 2),
    user_id        BIGINT,
    user_session   UUID
);
SQL

shopt -s nullglob
csv_files=(/data/*.csv)

if (( ${#csv_files[@]} == 0 )); then
  echo "No CSV files found in /data" >&2
  exit 1
fi

for csv_file in "${csv_files[@]}"; do
  echo "Importing ${csv_file} into events..."
  psql --set=ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" \
    --dbname "$POSTGRES_DB" \
    --command="COPY events (event_time, event_type, product_id, category_id, category_code, brand, price, user_id, user_session) FROM '${csv_file}' WITH (FORMAT csv, HEADER true, ENCODING 'UTF8');"
done

psql --set=ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" <<'SQL'
CREATE INDEX events_event_time_idx ON events (event_time);
CREATE INDEX events_product_id_idx ON events (product_id);
CREATE INDEX events_user_id_idx ON events (user_id);
CREATE INDEX events_event_type_idx ON events (event_type);
ANALYZE events;
SQL

echo "CSV initialization completed."
