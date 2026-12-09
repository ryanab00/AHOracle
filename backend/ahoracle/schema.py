"""Create tables and apply small additive upgrades to existing databases.

`create_all` adds missing tables but never alters existing ones, so columns
added after a database was created are listed here and added if absent.
"""
from __future__ import annotations

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from .models import Base

# (table, column, DDL type + default) — additive only.
_ADDED_COLUMNS = [
    ("market_daily", "source", "VARCHAR(24) DEFAULT 'scan'"),
    ("dim_realms", "market_realm_id", "INTEGER"),
    ("contributors", "auth_provider", "VARCHAR(16)"),
    ("contributors", "external_id", "VARCHAR(64)"),
    ("dim_items", "item_class", "VARCHAR(40)"),
    ("dim_items", "item_subclass", "VARCHAR(40)"),
    ("dim_items", "required_level", "INTEGER"),
    ("dim_items", "equip_slot", "VARCHAR(32)"),
]


def ensure_schema(engine: Engine) -> None:
    Base.metadata.create_all(engine)
    insp = inspect(engine)
    with engine.begin() as conn:
        for table, column, ddl in _ADDED_COLUMNS:
            if column not in {c["name"] for c in insp.get_columns(table)}:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
