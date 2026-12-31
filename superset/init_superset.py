import os
from pathlib import Path

from sqlalchemy.engine import URL

from superset import db
from superset.app import create_app

app = create_app()

with app.app_context():
    from superset.models.core import Database

    security_manager = app.appbuilder.sm
    admin_username = "admin"

    if security_manager.find_user(username=admin_username) is None:
        admin_password = Path(
            "/run/secrets/superset_admin_password"
        ).read_text(encoding="utf-8").strip()
        security_manager.add_user(
            admin_username,
            "Admin",
            "User",
            "admin@localhost",
            security_manager.find_role("Admin"),
            admin_password,
        )

    analytics_uri = URL.create(
        "postgresql+psycopg2",
        os.environ["POSTGRES_USER"],
        os.environ.get("POSTGRES_PASSWORD"),
        "postgres",
        5432,
        os.environ["POSTGRES_DB"],
    ).render_as_string(hide_password=False)

    analytics_database = (
        db.session.query(Database)
        .filter_by(database_name="ecommerce")
        .one_or_none()
    )
    if analytics_database is None:
        analytics_database = Database(database_name="ecommerce")
        db.session.add(analytics_database)

    analytics_database.set_sqlalchemy_uri(analytics_uri)
    analytics_database.expose_in_sqllab = True
    db.session.commit()
