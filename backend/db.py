import os

from dotenv import load_dotenv
from sqlalchemy import create_engine

load_dotenv()
url = (
    os.environ["DATABASE_URL"]
    .replace("postgres://", "postgresql+psycopg://", 1)
    .replace("postgresql://", "postgresql+psycopg://", 1)
)


def connection_url(value):
    from sqlalchemy.engine import make_url

    parsed = make_url(value)
    if (parsed.host or "").lower().endswith(".neon.tech"):
        if "-pooler." in parsed.host or "host" in parsed.query:
            raise ValueError("Use a direct Neon endpoint for session locks")
        parsed = parsed.update_query_dict(
            {"sslmode": "verify-full", "sslrootcert": "system"}
        )
    return parsed


engine = create_engine(
    connection_url(url),
    pool_pre_ping=True,
    hide_parameters=True,
    pool_size=max(2, int(os.getenv("DB_POOL_SIZE", "5"))),
    max_overflow=2 if os.getenv("INTEGRATED_WORKER") == "1" else 5,
    pool_timeout=8,
    pool_recycle=900,
    connect_args={
        "connect_timeout": 8,
        "options": "-c statement_timeout=20000 -c lock_timeout=8000",
    }
    if os.getenv("APP_ENV") == "production"
    else {},
)
