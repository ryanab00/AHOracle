#!/usr/bin/env python3
"""AHOracle command line.

Commands:
    ingest       Import AH addon data (AHOracle, AHDB, aux, Auctionator) into the DB
    sources      List supported addons
    inspect      Row counts per realm / faction
    create-key   Create a contributor API key for POST /v1/ingest
    contributors List contributors (signed-in accounts, CLI keys, anonymous)
    ban          Block a contributor's uploads and revoke their keys (--undo to lift)
    realm        Show or correct a realm's flavor

Examples:
    python cli.py ingest --sv-file path/to/AHOracle.lua
    python cli.py ingest --realm Doomhowl --region US      # files from addon < 1.4
    python cli.py inspect
    python cli.py create-key --name "guildmate"
    python cli.py --db "$AHORACLE_DB_URL" contributors
    python cli.py --db "$AHORACLE_DB_URL" ban 42
    python cli.py realm doomhowl --flavor hardcore
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from ahoracle.addon_data import client_dir_of, realms_from_results, update_installed_addons  # noqa: E402
from ahoracle.auth import create_contributor, revoke_all_keys  # noqa: E402
from ahoracle.config import find_addon_files, load as load_config  # noqa: E402
from ahoracle.sources import SOURCES, source_for  # noqa: E402
from ahoracle.db import default_db_url, make_engine  # noqa: E402
from ahoracle.schema import ensure_schema  # noqa: E402
from ahoracle.models import (  # noqa: E402
    AuctionEventLog, Base, Contributor, DimItem, DimRealm, LiveAuctionBook, MarketDaily, ScanLog,
)
from ahoracle.realms import FLAVORS, find_realm  # noqa: E402
from ahoracle.uploader import format_result, process_file  # noqa: E402


def _engine(args):
    engine = make_engine(args.db or default_db_url())
    ensure_schema(engine)
    return engine


def cmd_ingest(args) -> int:
    cfg = load_config()
    files = [Path(f) for f in args.sv_file] if args.sv_file else find_addon_files()
    files = [f for f in files if f.exists()]
    if not files:
        print("error: no supported AH addon data found; pass --sv-file", file=sys.stderr)
        return 1
    if args.db:
        cfg["db_url"] = args.db
    if args.region:
        cfg["region"] = args.region
    if args.realm:
        cfg["realm"] = args.realm
    cfg["region"] = cfg.get("region") or "US"
    if args.local:
        cfg["api_url"] = cfg["api_key"] = None
        cfg["local"] = True

    realms_by_client: dict = {}
    for f in files:
        src = source_for(f)
        try:
            mode, results = process_file(f, cfg)
        except Exception as e:
            print(f"{f}")
            print(f"  error: {e.__class__.__name__}: {e}")
            continue
        print(f"{f}  [{src.label if src else '?'} -> {mode}]")
        for r in results:
            print("  " + format_result(r))
        if not results:
            print("  (nothing to import)")
        realms_by_client.setdefault(client_dir_of(f), set()).update(realms_from_results(results))
    update_installed_addons(realms_by_client, cfg)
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


def cmd_sources(args) -> int:
    for src in SOURCES:
        print(f"{src.name:<12} {src.label:<20} {', '.join(src.files)}")
    return 0


def cmd_create_key(args) -> int:
    with Session(_engine(args)) as s:
        c, key = create_contributor(s, args.name)
        s.commit()
        print(f"contributor #{c.contributor_id} {c.name!r}")
        print(f"API key (shown once, store it now): {key}")
    return 0


def cmd_contributors(args) -> int:
    with Session(_engine(args)) as s:
        rows = s.scalars(select(Contributor).order_by(Contributor.scans_accepted.desc())).all()
        print(f"{'id':>5}  {'name':<24} {'via':<10} {'scans':>6} {'rejected':>8} {'dropped':>8}  status")
        for c in rows:
            print(f"{c.contributor_id:>5}  {c.name[:24]:<24} {c.auth_provider or '-':<10} {c.scans_accepted:>6} "
                  f"{c.scans_rejected:>8} {c.listings_dropped:>8}  {'active' if c.is_active else 'BANNED'}")
    return 0


def cmd_ban(args) -> int:
    with Session(_engine(args)) as s:
        c = s.get(Contributor, args.contributor_id)
        if c is None:
            print(f"error: no contributor #{args.contributor_id}", file=sys.stderr)
            return 1
        c.is_active = bool(args.undo)
        revoked = 0 if args.undo else revoke_all_keys(s, c)
        s.commit()
        state = "active again (they need to sign in for a new key)" if args.undo else f"banned, {revoked} keys revoked"
        print(f"#{c.contributor_id} {c.name!r}: {state}")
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
    p.add_argument("--sv-file", type=Path, action="append",
                   help="File to read (repeatable); default: every supported addon file found")
    p.add_argument("--realm", help="Realm for files that don't record it (AHOracle < 1.4)")
    p.add_argument("--region", help="Region for addons that don't record it (default US)")
    p.add_argument("--local", action="store_true", help="Ignore configured API, write locally")
    p.set_defaults(fn=cmd_ingest)

    sub.add_parser("inspect", help="Row counts per realm/faction").set_defaults(fn=cmd_inspect)
    sub.add_parser("sources", help="List supported AH addons").set_defaults(fn=cmd_sources)

    p = sub.add_parser("create-key", help="Create a contributor API key")
    p.add_argument("--name", required=True)
    p.set_defaults(fn=cmd_create_key)

    sub.add_parser("contributors", help="List contributors").set_defaults(fn=cmd_contributors)

    p = sub.add_parser("ban", help="Block a contributor's uploads and revoke their keys")
    p.add_argument("contributor_id", type=int)
    p.add_argument("--undo", action="store_true", help="Lift the ban")
    p.set_defaults(fn=cmd_ban)

    p = sub.add_parser("realm", help="Show or fix a realm's flavor")
    p.add_argument("slug")
    p.add_argument("--region")
    p.add_argument("--flavor", choices=sorted(FLAVORS))
    p.set_defaults(fn=cmd_realm)

    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
