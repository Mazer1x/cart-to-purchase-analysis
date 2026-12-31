#!/usr/bin/env bash
set -Eeuo pipefail

psql --set=ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" <<'SQL'
SELECT format('CREATE DATABASE %I OWNER %I', 'superset_meta', current_user)
WHERE NOT EXISTS (
    SELECT 1 FROM pg_database WHERE datname = 'superset_meta'
)\gexec
SQL
