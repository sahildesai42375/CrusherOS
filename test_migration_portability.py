
import os
from pathlib import Path

os.environ["DATABASE_URL"] = (
    "sqlite:///migration_portability_test.db"
)

from app import app, db
from flask_migrate import upgrade
from sqlalchemy import text

test_db = (
    Path(app.instance_path)
    / "migration_portability_test.db"
)

try:
    with app.app_context():
        print("Testing fresh SQLite migration...")

        upgrade()

        revision = db.session.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one()

        table_count = db.session.execute(
            text(
                "SELECT COUNT(*) FROM sqlite_master "
                "WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'"
            )
        ).scalar_one()

        print("Migration revision:", revision)
        print("Tables created:", table_count)

        assert revision == "a4beb7d0b8ea"
        assert table_count == 17

        print("SQLite migration portability: PASS")

        db.session.remove()
        db.engine.dispose()

finally:
    if test_db.exists():
        test_db.unlink()

    print("Temporary SQLite database removed.")
