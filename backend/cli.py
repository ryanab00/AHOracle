#!/usr/bin/env python3
"""AHOracle command line.

Commands:
    ingest       Parse a SavedVariables file into the local DB (or upload, if configured)
    inspect      Row counts per realm / faction
    create-key   Create a contributor API key for POST /v1/ingest
    realm        Show or correct a realm's flavor

Examples:
    python cli.py ingest --sv-file path/to/AHOracle.lua
    python cli.py ingest --realm Doomhowl --region US      # files from addon < 1.4
    python cli.py inspect
    python cli.py create-key --name "guildmate"
    python cli.py realm doomhowl --flavor hardcore
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from ahoracle.auth import create_contributor  # noqa: E402
from ahoracle.config import find_sv_file, load as load_config  # noqa: E402
from ahoracle.db import default_db_url, make_engine  # noqa: E402
from ahoracle.models import (  # noqa: E402
    AuctionEventLog, Base, Contributor, DimItem, DimRealm, LiveAuctionBook, MarketDaily, ScanLog,
)
from ahoracle.realms import FLAVORS, find_realm  # noqa: E402
from ahoracle.uploader import format_result, process_file  # noqa: E402


def _engine(args):
    engine = make_engine(args.db or default_db_url())
    Base.metadata.create_all(engine)
    return engine


def cmd_ingest(args) -> int:
    cfg = load_config()
    sv = args.sv_file or (Path(cfg["sv_file"]) if cfg.get("sv_file") else None) or find_sv_file()
    if not sv or not Path(sv).exists():
        print("error: could not find AHOracle.lua; pass --sv-file", file=sys.stderr)
        return 1
    if args.db:
        cfg["db_url"] = args.db
    if args.realm:
        cfg["realm"], cfg["region"] = args.realm, args.region or "US"
    if args.local:
        cfg["api_url"] = cfg["api_key"] = None

    mode, results = process_file(Path(sv), cfg)
    print(f"{sv}  ->  {mode}")
    for r in results:
        print("  " + format_result(r))
    if not results:
        print("  (no scans found)")
    return 0


def cmd_inspect(args) -> int:
    with Session(_engine(args)) as s:
        print(f"database: {s.get_bind().url.render_as_string(hide_password=True)}\n")
        realms = {r.realm_id: r for r in s.scalars(select(DimRealm))}
        if not realms:
            print("(no realms yet; run `python cli.py ingest`)")

        def per_realm(model):
            return {(rid, f): n for rid, f, n in s.execute(
                select(model.realm_id, model.faction, func.count()).group_by(model.realm_id, model.faction))}

        scans, live, events, bars = (per_realm(m) for m in (ScanLog, LiveAuctionBook, AuctionEventLog, MarketDaily))
        print(f"{'realm':<26} {'faction':<9} {'scans':>6} {'live':>8} {'events':>8} {'daily bars':>11}")
        for key in sorted(set(scans) | set(live) | set(bars)):
            r = realms.get(key[0])
            name = f"{r.region}-{r.name} ({r.flavor})" if r else str(key[0])
            print(f"{name:<26} {key[1]:<9} {scans.get(key, 0):>6} {live.get(key, 0):>8,} "
                  f"{events.get(key, 0):>8,} {bars.get(key, 0):>11,}")
        print(f"\nitems: {s.scalar(select(func.count()).select_from(DimItem)):,}   "
              f"contributors: {s.scalar(select(func.count()).select_from(Contributor))}")
    return 0


def cmd_create_key(args) -> int:
    with Session(_engine(args)) as s:
        c, key = create_contributor(s, args.name)
        s.commit()
        print(f"contributor #{c.contributor_id} {c.name!r}")
        print(f"API key (shown once, store it now): {key}")
    return 0


def cmd_realm(args) -> int:
    with Session(_engine(args)) as s:
        r = find_realm(s, args.region, args.slug)
        if r is None:
            print(f"error: no unique realm {args.slug!r}", file=sys.stderr)
            return 1
        if args.flavor:
            r.flavor = args.flavor
            s.commit()
        print(f"{r.realm_id}: {r.region}-{r.name} slug={r.slug} flavor={r.flavor}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="AHOracle CLI")
    ap.add_argument("--db", help="SQLAlchemy URL (default: local backend/ahoracle.db)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("ingest", help="Parse SavedVariables into the DB (or upload if configured)")
    p.add_argument("--sv-file", type=Path)
    p.add_argument("--realm", help="Realm for files from addon < 1.4")
    p.add_argument("--region", help="Region for --realm (default US)")
    p.add_argument("--local", action="store_true", help="Ignore configured API, write locally")
    p.set_defaults(fn=cmd_ingest)

    sub.add_parser("inspect", help="Row counts per realm/faction").set_defaults(fn=cmd_inspect)

    p = sub.add_parser("create-key", help="Create a contributor API key")
    p.add_argument("--name", required=True)
    p.set_defaults(fn=cmd_create_key)

    p = sub.add_parser("realm", help="Show or fix a realm's flavor")
    p.add_argument("slug")
    p.add_argument("--region")
    p.add_argument("--flavor", choices=sorted(FLAVORS))
    p.set_defaults(fn=cmd_realm)

    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
