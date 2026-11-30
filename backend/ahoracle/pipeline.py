"""Scan ingestion: diff, classify, roll up, store.

Works on both SQLite (local / contributors) and PostgreSQL (hosted). All
aggregation happens in Python so no dialect-specific SQL is needed.

A scan handed to `ingest_scan` is a plain dict (see `ScanIn` in
api/ingest.py for the validated wire format):

    {
      "realm":  {"region": "US", "name": "Doomhowl"},
      "client": {"interface": 11507, "season": 12, "hardcore": True, "addon_version": "1.4.0"},
      "faction": "Horde", "zone": "Orgrimmar", "scan_timestamp": 1795189160,
      "listings": [{"item_id", "item_name", "seller", "stack_size",
                    "unit_buyout_price", "time_left"}, ...]
    }
"""
from __future__ import annotations

import json
import time
from collections import Counter, defaultdict
from typing import Iterable

from sqlalchemy import delete, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from .models import (
    AuctionEventLog, CapturedRecipe, DimItem, ImportLog, LiveAuctionBook, MarketDaily, ScanLog,
)
from .realms import derive_flavor, forever_market_name, get_or_create_realm, link_connected

DAY = 86400

# Vanished listings are kept raw this long, then only exist as daily rollups.
RAW_EVENT_RETENTION_DAYS = 14

# Listings priced this many times above/below the item's recent market value
# are dropped as likely bad data (or poisoning). Only applied when a reference
# price exists.
OUTLIER_FACTOR = 100

# Hours remaining implied by GetAuctionItemTimeLeft codes (Classic: 2/8/24h listings).
#   code: (min_hours_left, max_hours_left)
TIME_LEFT_HOURS = {1: (0.0, 0.5), 2: (0.5, 2.0), 3: (2.0, 12.0), 4: (12.0, 24.0)}


# ─── Dialect-agnostic upsert ─────────────────────────────────────────────

def _insert_for(session: Session):
    name = session.get_bind().dialect.name
    if name == "postgresql":
        return postgresql.insert
    if name == "sqlite":
        return sqlite.insert
    raise RuntimeError(f"Unsupported database dialect: {name}")


def _chunks(rows: list[dict], size: int) -> Iterable[list[dict]]:
    for i in range(0, len(rows), size):
        yield rows[i:i + size]


def bulk_insert(session: Session, table, rows: list[dict], chunk_size: int = 500) -> None:
    if not rows:
        return
    insert = _insert_for(session)
    for chunk in _chunks(rows, chunk_size):
        session.execute(insert(table).values(chunk))


def bulk_upsert(session: Session, table, rows: list[dict], keys: list[str],
                chunk_size: int = 500) -> None:
    if not rows:
        return
    insert = _insert_for(session)
    for chunk in _chunks(rows, chunk_size):
        stmt = insert(table).values(chunk)
        update = {c: getattr(stmt.excluded, c) for c in chunk[0] if c not in keys}
        if update:
            stmt = stmt.on_conflict_do_update(index_elements=keys, set_=update)
        else:
            stmt = stmt.on_conflict_do_nothing(index_elements=keys)
        session.execute(stmt)


# ─── Pricing ─────────────────────────────────────────────────────────────

def market_value(listings: list[tuple[int, int]]) -> int:
    """TSM-style market value from [(unit_price, stack_size), ...].

    Walk units from cheapest up. Always take the cheapest 15% of units; keep
    going up to 30% while the next price is within 20% of the last one taken.
    Return the unit-weighted mean of what was taken. This ignores both lone
    bargain listings' outsized effect on the median and the long tail of
    overpriced listings that never sell.
    """
    if not listings:
        return 0
    rows = sorted(listings)
    total_units = sum(q for _, q in rows)
    floor_units = max(1, int(total_units * 0.15))
    cap_units = max(floor_units, int(total_units * 0.30))

    taken = 0
    value = 0
    last_price = rows[0][0]
    for price, qty in rows:
        if taken >= cap_units:
            break
        if taken >= floor_units and price > last_price * 1.2:
            break
        take = min(qty, cap_units - taken)
        taken += take
        value += price * take
        last_price = price
    return value // taken if taken else rows[0][0]


def weighted_median(listings: list[tuple[int, int]]) -> int:
    rows = sorted(listings)
    half = sum(q for _, q in rows) / 2
    running = 0
    for price, qty in rows:
        running += qty
        if running >= half:
            return price
    return rows[-1][0] if rows else 0


def item_stats(listings: list[dict]) -> dict[int, dict]:
    by_item: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for l in listings:
        by_item[l["item_id"]].append((l["unit_buyout_price"], l["stack_size"]))
    out = {}
    for item_id, rows in by_item.items():
        out[item_id] = {
            "market_value": market_value(rows),
            "min_buyout": min(p for p, _ in rows),
            "median_price": weighted_median(rows),
            "supply": sum(q for _, q in rows),
            "listings": len(rows),
        }
    return out


# ─── Validation against history ──────────────────────────────────────────

def _reference_prices(session: Session, realm_id: int, faction: str, scan_ts: int) -> dict[int, int]:
    """Latest market value per item over the previous 14 days."""
    cutoff = scan_ts - 14 * DAY
    stmt = (
        select(MarketDaily.item_id, MarketDaily.market_value)
        .where(MarketDaily.realm_id == realm_id, MarketDaily.faction == faction,
               MarketDaily.day >= cutoff, MarketDaily.market_value.is_not(None))
        .order_by(MarketDaily.day)
    )
    return {item_id: mv for item_id, mv in session.execute(stmt) if mv}


def drop_outliers(listings: list[dict], reference: dict[int, int]) -> tuple[list[dict], int]:
    kept, dropped = [], 0
    for l in listings:
        ref = reference.get(l["item_id"])
        p = l["unit_buyout_price"]
        if ref and (p > ref * OUTLIER_FACTOR or p * OUTLIER_FACTOR < ref):
            dropped += 1
            continue
        kept.append(l)
    return kept, dropped


# ─── Vanished-listing detection ──────────────────────────────────────────

def classify_vanish(time_left: int, gap_seconds: int) -> str:
    """SOLD if the listing vanished before it could possibly have expired."""
    bounds = TIME_LEFT_HOURS.get(time_left or 0)
    if bounds and gap_seconds / 3600 < bounds[0]:
        return "SOLD"
    return "UNKNOWN"


def detect_vanished(previous: list[LiveAuctionBook], current: list[dict], scan_ts: int) -> list[dict]:
    """Multiset diff of the previous book against the current scan.

    Keys are (item, seller, stack, price) with counts, so two identical stacks
    from the same seller are tracked separately. A vanished listing whose
    seller now has the same item+stack at a different price is RELISTED
    (an undercut/repost), not a sale.
    """
    cur_exact = Counter(
        (l["item_id"], l.get("seller") or "", l["stack_size"], l["unit_buyout_price"])
        for l in current
    )
    # New listings (not carried over) by (item, seller, stack), for relist matching.
    prev_exact = Counter(
        (r.item_id, r.seller or "", r.stack_size, r.unit_buyout_price) for r in previous
    )
    new_by_iss = Counter()
    for key, n in cur_exact.items():
        extra = n - prev_exact.get(key, 0)
        if extra > 0 and key[1]:
            new_by_iss[key[:3]] += extra

    remaining = dict(cur_exact)
    events = []
    for r in previous:
        key = (r.item_id, r.seller or "", r.stack_size, r.unit_buyout_price)
        if remaining.get(key, 0) > 0:
            remaining[key] -= 1
            continue
        iss = key[:3]
        # Relists can only be recognised when we know who the seller is.
        if r.seller and new_by_iss.get(iss, 0) > 0:
            new_by_iss[iss] -= 1
            kind = "RELISTED"
        else:
            kind = classify_vanish(r.time_left, scan_ts - r.scan_timestamp)
        events.append({
            "realm_id": r.realm_id,
            "faction": r.faction,
            "item_id": r.item_id,
            "seller": r.seller,
            "unit_price": r.unit_buyout_price,
            "quantity": r.stack_size,
            "time_left": r.time_left or 0,
            "last_seen": r.scan_timestamp,
            "detected_at": scan_ts,
            "disappearance_type": kind,
        })
    return events


# ─── Daily rollup ────────────────────────────────────────────────────────

def merge_daily(session: Session, realm_id: int, faction: str, scan_ts: int,
                stats: dict[int, dict], events: list[dict]) -> int:
    day = (scan_ts // DAY) * DAY

    sales: dict[int, dict] = defaultdict(lambda: {"sold_units": 0, "sold_value": 0, "unknown_units": 0})
    for e in events:
        s = sales[e["item_id"]]
        if e["disappearance_type"] == "SOLD":
            s["sold_units"] += e["quantity"]
            s["sold_value"] += e["quantity"] * e["unit_price"]
        elif e["disappearance_type"] == "UNKNOWN":
            s["unknown_units"] += e["quantity"]

    item_ids = set(stats) | set(sales)
    existing = {
        b.item_id: b for b in session.scalars(
            select(MarketDaily).where(MarketDaily.day == day, MarketDaily.realm_id == realm_id,
                                      MarketDaily.faction == faction)
            .execution_options(populate_existing=True)
        )
    }

    rows = []
    for item_id in item_ids:
        st = stats.get(item_id)
        sl = sales.get(item_id, {"sold_units": 0, "sold_value": 0, "unknown_units": 0})
        old = existing.get(item_id)
        row = {"day": day, "realm_id": realm_id, "faction": faction, "item_id": item_id,
               "source": "scan"}

        if old is not None and (old.source or "scan") != "scan":
            # A day previously filled from price points: the scan replaces it,
            # keeping the lower min buyout since both were really observed.
            prior_min = old.min_buyout
            old = None
        else:
            prior_min = None

        if old is None:
            mv = st["market_value"] if st else None
            row.update(
                open_price=mv, high_price=mv, low_price=mv, close_price=mv, market_value=mv,
                min_buyout=min((x for x in (st["min_buyout"] if st else None, prior_min)
                                if x is not None), default=None),
                median_price=st["median_price"] if st else None,
                supply=st["supply"] if st else 0,
                listings=st["listings"] if st else 0,
                scan_count=1, **sl,
            )
        else:
            row.update(
                open_price=old.open_price, high_price=old.high_price, low_price=old.low_price,
                close_price=old.close_price, market_value=old.market_value,
                min_buyout=old.min_buyout, median_price=old.median_price,
                supply=0, listings=0, scan_count=(old.scan_count or 0) + 1,
                sold_units=(old.sold_units or 0) + sl["sold_units"],
                sold_value=(old.sold_value or 0) + sl["sold_value"],
                unknown_units=(old.unknown_units or 0) + sl["unknown_units"],
            )
            if st:
                mv = st["market_value"]
                priced_scans = max(1, old.scan_count or 1)
                row.update(
                    open_price=old.open_price if old.open_price is not None else mv,
                    high_price=max(x for x in (old.high_price, mv) if x is not None),
                    low_price=min(x for x in (old.low_price, mv) if x is not None),
                    close_price=mv,
                    market_value=(mv if old.market_value is None else
                                  (old.market_value * priced_scans + mv) // (priced_scans + 1)),
                    min_buyout=min(x for x in (old.min_buyout, st["min_buyout"]) if x is not None),
                    median_price=st["median_price"],
                    supply=st["supply"], listings=st["listings"],
                )
        rows.append(row)

    bulk_upsert(session, MarketDaily, rows, ["day", "realm_id", "faction", "item_id"])
    return len(rows)


# ─── Price points (aux, Auctionator, fragments, ...) ─────────────────────

def ingest_prices(session: Session, rec: dict, contributor_id: int | None = None,
                  now: int | None = None) -> dict:
    """Merge one PricePoints record into market_daily. Caller commits.

    Only fills days that have no full-scan data: a scan-built bar is always
    better than "the cheapest price someone saw". Repeated imports of the
    same history are idempotent (the lowest observed price wins).
    """
    now = now or int(time.time())
    realm = get_or_create_realm(session, rec["realm"]["region"], rec["realm"]["name"], "unknown")
    faction, source = rec["faction"], rec["source"]
    summary = {"realm": f"{realm.region}-{realm.name}", "faction": faction, "source": source}

    obs = [o for o in rec["observations"] if o["day"] <= now]
    reference = _reference_prices(session, realm.realm_id, faction, now)
    kept, dropped = [], 0
    for o in obs:
        ref = reference.get(o["item_id"])
        p = o["min_buyout"]
        if ref and (p > ref * OUTLIER_FACTOR or p * OUTLIER_FACTOR < ref):
            dropped += 1
        else:
            kept.append(o)

    days = sorted({o["day"] for o in kept})
    existing = {}
    if days:
        for b in session.scalars(
            select(MarketDaily).where(MarketDaily.realm_id == realm.realm_id,
                                      MarketDaily.faction == faction,
                                      MarketDaily.day.in_(days))
            .execution_options(populate_existing=True)
        ):
            existing[(b.day, b.item_id)] = b

    rows, scan_days = [], 0
    for o in kept:
        old = existing.get((o["day"], o["item_id"]))
        if old is not None and (old.source or "scan") == "scan":
            scan_days += 1
            continue
        price = o["min_buyout"] if old is None or old.min_buyout is None else min(old.min_buyout, o["min_buyout"])
        qty = max((old.supply or 0) if old else 0, o.get("quantity") or 0)
        rows.append({
            "day": o["day"], "realm_id": realm.realm_id, "faction": faction,
            "item_id": o["item_id"], "source": source,
            "open_price": None, "high_price": None, "low_price": None, "close_price": None,
            "market_value": None, "median_price": None, "min_buyout": price,
            "supply": qty, "listings": 0, "scan_count": 0,
            "sold_units": 0, "sold_value": 0, "unknown_units": 0,
        })
    bulk_upsert(session, MarketDaily, rows, ["day", "realm_id", "faction", "item_id"])

    session.add(ImportLog(
        realm_id=realm.realm_id, faction=faction, source=source, observations=len(obs),
        rows_written=len(rows), first_day=days[0] if days else None,
        last_day=days[-1] if days else None, imported_at=now, contributor_id=contributor_id,
    ))
    session.flush()
    return {**summary, "observations": len(obs), "written": len(rows),
            "kept_scan_days": scan_days, "dropped": dropped,
            "first_day": days[0] if days else None, "last_day": days[-1] if days else None}


# ─── Entry point ─────────────────────────────────────────────────────────

_NO_SELLER = {"", "unknown", "?"}


def _normalize_listing(l: dict) -> dict:
    """Missing sellers are stored as NULL however the source spelled them,
    so the same listing keys identically scan to scan."""
    seller = l.get("seller")
    if seller is not None and str(seller).strip().lower() in _NO_SELLER:
        seller = None
    return {**l, "seller": seller}


def _upsert_item_names(session: Session, listings: list[dict]) -> None:
    names = {l["item_id"]: l["item_name"] for l in listings if l.get("item_name")}
    if not names:
        return
    known = {
        i for (i,) in session.execute(select(DimItem.item_id).where(DimItem.item_id.in_(list(names))))
    }
    bulk_upsert(session, DimItem,
                [{"item_id": i, "item_name": n} for i, n in names.items() if i not in known],
                ["item_id"])


def ingest_scan(session: Session, scan: dict, contributor_id: int | None = None,
                now: int | None = None, event_retention_days: int = RAW_EVENT_RETENTION_DAYS) -> dict:
    """Ingest one full scan of one realm+faction AH. Caller commits.

    `event_retention_days` can be shorter for this realm+faction: hourly API
    snapshots of busy houses make far more vanished-listing rows than addon scans."""
    now = now or int(time.time())
    client = scan.get("client") or {}
    realm_info = scan["realm"]
    faction = scan["faction"]
    scan_ts = int(scan["scan_timestamp"])

    flavor = derive_flavor(client.get("interface"), client.get("season"), client.get("hardcore"))
    name, connected = realm_info["name"], realm_info.get("connected")
    if flavor == "forever":   # megaserver: shards aren't realms
        name, connected = forever_market_name(name), None
    realm = get_or_create_realm(session, realm_info["region"], name, flavor, resolve=False)
    # Connected realms share one AH: file the scan under the cluster's market realm.
    realm = link_connected(session, realm, connected)
    summary = {"realm": f"{realm.region}-{realm.name}", "faction": faction,
               "scan_timestamp": scan_ts, "zone": scan.get("zone")}

    if session.get(ScanLog, (realm.realm_id, faction, scan_ts)) is not None:
        return {**summary, "skipped": "already ingested"}

    latest = session.scalar(
        select(ScanLog.scan_timestamp)
        .where(ScanLog.realm_id == realm.realm_id, ScanLog.faction == faction)
        .order_by(ScanLog.scan_timestamp.desc()).limit(1)
    )
    if latest is not None and scan_ts < latest:
        return {**summary, "skipped": "older than the current order book"}

    listings, dropped = drop_outliers(
        [_normalize_listing(l) for l in scan["listings"]],
        _reference_prices(session, realm.realm_id, faction, scan_ts),
    )

    previous = list(session.scalars(
        select(LiveAuctionBook)
        .where(LiveAuctionBook.realm_id == realm.realm_id, LiveAuctionBook.faction == faction)
        .execution_options(populate_existing=True)
    ))
    events = detect_vanished(previous, listings, scan_ts)
    bulk_insert(session, AuctionEventLog, events)

    session.execute(delete(LiveAuctionBook).where(
        LiveAuctionBook.realm_id == realm.realm_id, LiveAuctionBook.faction == faction))
    bulk_insert(session, LiveAuctionBook, [
        {
            "realm_id": realm.realm_id, "faction": faction, "scan_timestamp": scan_ts,
            "item_id": l["item_id"], "item_name": l.get("item_name"),
            "seller": l.get("seller"), "stack_size": l["stack_size"],
            "unit_buyout_price": l["unit_buyout_price"], "time_left": l.get("time_left") or 0,
        }
        for l in listings
    ])

    _upsert_item_names(session, listings)
    bars = merge_daily(session, realm.realm_id, faction, scan_ts, item_stats(listings), events)

    session.execute(delete(AuctionEventLog).where(
        AuctionEventLog.detected_at < now - RAW_EVENT_RETENTION_DAYS * DAY))
    if event_retention_days < RAW_EVENT_RETENTION_DAYS:
        session.execute(delete(AuctionEventLog).where(
            AuctionEventLog.realm_id == realm.realm_id, AuctionEventLog.faction == faction,
            AuctionEventLog.detected_at < now - event_retention_days * DAY))

    session.add(ScanLog(
        realm_id=realm.realm_id, faction=faction, scan_timestamp=scan_ts,
        zone=scan.get("zone"), listing_count=len(listings), dropped_count=dropped,
        vanished_count=len(events), ingested_at=now, contributor_id=contributor_id,
        client_interface=client.get("interface"), client_season=client.get("season"),
        addon_version=client.get("addon_version"),
    ))
    session.flush()

    kinds = Counter(e["disappearance_type"] for e in events)
    return {**summary, "skipped": False, "listings": len(listings), "dropped": dropped,
            "vanished": len(events), "sold": kinds["SOLD"], "relisted": kinds["RELISTED"],
            "unknown": kinds["UNKNOWN"], "daily_bars": bars}


# ─── Recipes ─────────────────────────────────────────────────────────────

def ingest_recipes(session: Session, rec: dict, now: int | None = None) -> dict:
    """Upsert recipes captured from profession windows, per game flavor. Caller commits.

    rec = {"client": {interface, season, hardcore},
           "recipes": [{name, profession, spell_id, output_item_id, made_min,
                        made_max, reagents: {item_id: count}, seen_at}, ...]}
    The newest report of a recipe wins (recipes can change between patches).
    """
    now = now or int(time.time())
    client = rec.get("client") or {}
    flavor = derive_flavor(client.get("interface"), client.get("season"), client.get("hardcore"))
    rows = {}
    for r in rec.get("recipes") or []:
        key = f"{r['profession']}:{r['name']}"[:160]
        rows[key] = {
            "flavor": flavor, "recipe_key": key, "name": r["name"][:120],
            "profession": r["profession"][:40], "spell_id": r.get("spell_id"),
            "output_item_id": r.get("output_item_id"),
            "made_min": max(1, int(r.get("made_min") or 1)),
            "made_max": max(1, int(r.get("made_max") or r.get("made_min") or 1)),
            "reagents": json.dumps({str(k): int(v) for k, v in r["reagents"].items()}, sort_keys=True),
            "interface": int(client.get("interface") or 0),
            "last_seen": min(int(r.get("seen_at") or now), now),
        }
    if not rows:
        return {"flavor": flavor, "recipes": 0, "new": 0}
    seen = dict(session.execute(
        select(CapturedRecipe.recipe_key, CapturedRecipe.first_seen)
        .where(CapturedRecipe.flavor == flavor, CapturedRecipe.recipe_key.in_(list(rows)))
    ).all())
    for key, row in rows.items():
        row["first_seen"] = seen.get(key, row["last_seen"])
    bulk_upsert(session, CapturedRecipe, list(rows.values()), ["flavor", "recipe_key"])
    return {"flavor": flavor, "recipes": len(rows), "new": len(rows) - len(seen)}
