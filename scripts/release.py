"""Private database initialization or read-only hosted startup check."""

import argparse

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

from backend.db import engine
from scripts.dataset import verify
from scripts.seed import load, seed


def verify_database():
    head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
    with engine.connect() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        version = db.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one()
        counts = tuple(
            db.execute(
                text(
                    "SELECT (SELECT count(*) FROM restaurants), (SELECT count(*) FROM dishes), (SELECT count(*) FROM dish_allergens)"
                )
            ).one()
        )
        if version != head or counts != (120, 3000, 3133):
            raise RuntimeError("Database requires private initialization")
        print("Verified schema and catalogue counts", version, counts)


def release():
    verify()
    load()
    with engine.connect() as db:
        if not db.scalar(text("SELECT pg_try_advisory_lock(7301801)")):
            raise RuntimeError("Another release is running")
        try:
            command.upgrade(Config("alembic.ini"), "head")
            print("Verified restaurants, dishes, allergen links", seed())
        finally:
            db.execute(text("SELECT pg_advisory_unlock(7301801)"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Check the initialized database without migrations or local data",
    )
    args = parser.parse_args()
    try:
        if args.verify_only:
            verify_database()
        else:
            release()
    except Exception:  # noqa: BLE001
        raise SystemExit(
            "Migration or seed verification failed. Release blocked."
        ) from None
