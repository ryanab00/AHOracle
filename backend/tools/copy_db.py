"""Copy every AHOracle table from one database to another (e.g. local SQLite -> hosted Postgres).

    python tools/copy_db.py                        # backend/ahoracle.db -> AHORACLE_DB_URL
    python tools/copy_db.py --source URL --dest URL

Rows that already exist in the destination (same primary key) are left alone,
so it's safe to re-run. Contributor API keys are copied too (they're stored
hashed).
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402
from sqlalchemy import Integer, func, select, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from ahoracle.db import default_db_url, make_engine  # noqa: E402
from ahoracle.models import Base  # noqa: E402
from ahoracle.pipeline import _insert_for  # noqa: E402
from ahoracle.schema import ensure_schema  # noqa: E402

BATCH = 2000


def main() -> int:
    load_dotenv(ROOT / ".env")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", default=f"sqlite:///{(ROOT / 'ahoracle.db').as_posix()}")
    ap.add_argument("--dest", default=None, help="default: AHORACLE_DB_URL / DATABASE_URL")
    args = ap.parse_args()
    dest_url = args.dest or default_db_url()
    if dest_url == args.source:
        print("error: source and destination are the same database", file=sys.stderr)
        return 1

    src, dst = make_engine(args.source), make_engine(dest_url)
    ensure_schema(src)   # older local files may lack newer columns
    ensure_schema(dst)
    print(f"source: {src.url.render_as_string(hide_password=True)}")
    print(f"dest:   {dst.url.render_as_string(hide_password=True)}")

    with src.connect() as s, Session(dst) as d:
        insert = _insert_for(d)
        for table in Base.metadata.sorted_tables:
            t0, n = time.time(), 0
            pk = [c.name for c in table.primary_key.columns]
            rows = s.execute(select(table)).mappings()
            while chunk := [dict(r) for r in rows.fetchmany(BATCH)]:
                d.execute(insert(table).values(chunk).on_conflict_do_nothing(index_elements=pk))
                n += len(chunk)
            d.commit()
            total = d.scalar(select(func.count()).select_from(table))
            print(f"  {table.name:<20} {n:>8,} copied  {total:>8,} in dest  ({time.time() - t0:.1f}s)")

            # Postgres: move serial sequences past the copied ids.
            if dst.dialect.name == "postgresql" and len(pk) == 1:
                col = table.primary_key.columns[0]
                if isinstance(col.type, Integer) and col.autoincrement in (True, "auto"):
                    seq = d.scalar(text("SELECT pg_get_serial_sequence(:t, :c)"),
                                   {"t": table.name, "c": col.name})
                    if seq:
                        d.execute(text(f"SELECT setval('{seq}', COALESCE((SELECT MAX({col.name}) "
                                       f"FROM {table.name}), 0) + 1, false)"))
                        d.commit()
    # Fresh tables have no planner statistics; without them some queries
    # pick very slow plans (seconds instead of milliseconds) until autovacuum runs.
    if dst.dialect.name == "postgresql":
        with dst.connect() as c:
            c.execution_options(isolation_level="AUTOCOMMIT").execute(text("ANALYZE"))
        print("  analyzed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
