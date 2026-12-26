import os

from alembic import context

from backend.db import engine
from backend.schema import metadata

if (
    os.getenv("APP_ENV") == "production"
    and getattr(getattr(context.config, "cmd_opts", None), "cmd", None)
    and context.config.cmd_opts.cmd[0].__name__ in {"downgrade", "stamp"}
):
    raise RuntimeError("Production requires forward-only migrations")
with engine.connect() as connection:
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()
