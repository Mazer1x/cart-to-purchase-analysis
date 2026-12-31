import os
from pathlib import Path

from sqlalchemy.engine import URL

SECRET_KEY = Path("/run/secrets/superset_secret_key").read_text(encoding="utf-8").strip()

SQLALCHEMY_DATABASE_URI = URL.create(
    "postgresql+psycopg2",
    os.environ["POSTGRES_USER"],
    os.environ.get("POSTGRES_PASSWORD"),
    "postgres",
    5432,
    "superset_meta",
).render_as_string(hide_password=False)

WTF_CSRF_ENABLED = True
ENABLE_PROXY_FIX = False
