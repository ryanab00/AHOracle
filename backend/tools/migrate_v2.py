"""Copy legacy single-realm data (schema v1) into the multi-realm schema (v2).

    python tools/migrate_v2.py --region US --realm Doomhowl --flavor anniversary

Source: $NEON_DATABASE_URL (or --source). Destination: the default DB
(local SQLite unless AHORACLE_DB_URL / DATABASE_URL is set) or --dest.

What is copied
  dim_items          as-is
  scan_log           tagged with the realm
  live_auction_book  current order book (time_left mapped back from duration_hours)
  ohlcv_session  ->  market_daily prices and supply

What is NOT copied
  auction_event_log / volume_summary_daily: v1 vanish detection over-counted
  (some scans report more vanished listings than the previous book held, and
  AHDB-sourced listings have no seller, so reposts can't be told from sales).
  Legacy days get sold/unknown = 0 rather than misleading volume.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from ahoracle.db import default_db_url, make_engine  # noqa: E402
from ahoracle.schema import ensure_schema  # noqa: E402
from ahoracle.models import (  # noqa: E402
    Base, DimItem, LiveAuctionBook, MarketDaily, ScanLog,
)
from ahoracle.pipeline import bulk_insert, bulk_upsert  # noqa: E402
from ahoracle.realms import FLAVORS, get_or_create_realm  # noqa: E402

# v1 addon wrote DURATION_HOURS = {1:24, 2:8, 3:2, 4:2} — invert what we can.
LEGACY_DURATION_TO_TIME_LEFT = {24: 1, 8: 2, 2: 3}


def main() -> int:
    load_dotenv(ROOT / ".env")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--region", required=True)
    ap.add_argument("--realm", required=True)
    ap.add_argument("--flavor", default="unknown", choices=sorted(FLAVORS))
    ap.add_argument("--source", default=os.getenv("NEON_DATABASE_URL"))
    ap.add_argument("--dest", default=None)
    args = ap.parse_args()
    if not args.source:
        print("error: no source DB (set NEON_DATABASE_URL or pass --source)", file=sys.stderr)
        return 1

    src = make_engine(args.source)
    dst = make_engine(args.dest or default_db_url())
    ensure_schema(dst)
    print(f"source: {src.url.render_as_string(hide_password=True)}")
    print(f"dest:   {dst.url.render_as_string(hide_password=True)}")

    with src.connect() as s, Session(dst) as d:
        realm = get_or_create_realm(d, args.region, args.realm, args.flavor)
        rid = realm.realm_id
        print(f"realm:  {realm.region}-{realm.name} ({realm.flavor}) -> realm_id {rid}")

        items = [dict(r._mapping) for r in s.execute(text(
            "SELECT item_id, item_name, max_stack_size, quality FROM dim_items"))]
        bulk_upsert(d, DimItem, items, ["item_id"])
        print(f"  dim_items          {len(items):>8,}")

        scans = list(s.execute(text(
            "SELECT faction, scan_timestamp, zone, listing_count, ingested_at FROM scan_log")))
        scans_per_day = Counter(((ts // 86400) * 86400, f) for f, ts, *_ in scans)
        bulk_upsert(d, ScanLog, [
            {"realm_id": rid, "faction": f, "scan_timestamp": ts,
             "zone": None if zone == args.realm else zone,  # AHDB put the realm in `zone`
             "listing_count": n, "dropped_count": 0, "vanished_count": 0,
             "ingested_at": ing, "addon_version": "legacy-v1"}
            for f, ts, zone, n, ing in scans
        ], ["realm_id", "faction", "scan_timestamp"])
        print(f"  scan_log           {len(scans):>8,}")

        d.execute(LiveAuctionBook.__table__.delete().where(LiveAuctionBook.realm_id == rid))
        live = [
            {"realm_id": rid, "faction": r.faction, "scan_timestamp": r.scan_timestamp,
             "item_id": r.item_id, "item_name": r.item_name,
             "seller": None if r.seller in (None, "", "Unknown") else r.seller,
             "stack_size": r.stack_size, "unit_buyout_price": r.unit_buyout_price,
             "time_left": LEGACY_DURATION_TO_TIME_LEFT.get(r.duration_hours or 0, 0)}
            for r in s.execute(text(
                "SELECT faction, scan_timestamp, item_id, item_name, seller, stack_size, "
                "unit_buyout_price, duration_hours FROM live_auction_book"))
        ]
        bulk_insert(d, LiveAuctionBook, live)
        print(f"  live_auction_book  {len(live):>8,}")

        bars = []
        for r in s.execute(text(
            "SELECT bucket_start, item_id, faction, low_price, median_price, avg_price, volume "
            "FROM ohlcv_session")):
            day = (r.bucket_start // 86400) * 86400
            n_scans = max(1, scans_per_day.get((day, r.faction), 1))
            # v1 high/open/close were raw listing prices (a single 999g listing set
            # "high"), so rebuild the bar from the robust median instead.
            mv = r.median_price or r.avg_price or r.low_price
            bars.append({
                "day": day, "realm_id": rid, "faction": r.faction, "item_id": r.item_id,
                "open_price": mv, "high_price": mv, "low_price": mv, "close_price": mv,
                "market_value": mv, "min_buyout": r.low_price, "median_price": r.median_price,
                # v1 summed listed units over every scan that day.
                "supply": (r.volume or 0) // n_scans, "listings": 0, "scan_count": n_scans,
                "sold_units": 0, "sold_value": 0, "unknown_units": 0,
            })
        bulk_upsert(d, MarketDaily, bars, ["day", "realm_id", "faction", "item_id"])
        print(f"  market_daily       {len(bars):>8,}")

        d.commit()
    print("done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
