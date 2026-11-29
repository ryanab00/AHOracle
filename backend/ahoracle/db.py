"""Database engine + view bootstrap."""
import os
from pathlib import Path
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse

from dotenv import load_dotenv
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine

import sys

# Developer setup: backend/.env. The packaged watcher (PyInstaller, sys.frozen)
# never reads a .env, so it can't pick up whatever folder it was launched from.
if not getattr(sys, "frozen", False):
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    load_dotenv()


# Local default: backend/ahoracle.db regardless of the working directory.
LOCAL_DB_PATH = Path(__file__).resolve().parent.parent / "ahoracle.db"


def default_db_url() -> str:
    """AHORACLE_DB_URL or DATABASE_URL (hosted Postgres) or the local SQLite file."""
    return (
        os.getenv("AHORACLE_DB_URL")
        or os.getenv("DATABASE_URL")
        or f"sqlite:///{LOCAL_DB_PATH.as_posix()}"
    )


def _normalize_url(url: str) -> str:
    """Ensure Postgres URLs use the psycopg (v3) driver and drop
    parameters the driver doesn't handle."""
    if url.startswith("postgresql://") and "+psycopg" not in url:
        url = "postgresql+psycopg://" + url[len("postgresql://"):]

    if "channel_binding" in url:
        parsed = urlparse(url)
        params = parse_qs(parsed.query)
        params.pop("channel_binding", None)
        url = urlunparse(parsed._replace(query=urlencode(params, doseq=True)))

    return url


def make_engine(db_url: str | None = None) -> Engine:
    url = _normalize_url(db_url or default_db_url())

    if url.startswith("postgresql"):
        return create_engine(
            url,
            pool_pre_ping=True,      # ping before checkout — hosted poolers drop idle conns
            pool_size=5,
            max_overflow=10,
            pool_recycle=300,        # recycle every 5 min, well under pooler timeout
        )

    # Local SQLite: WAL lets the API read while the watcher writes.
    engine = create_engine(url, connect_args={"timeout": 30})

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.close()

    return engine
