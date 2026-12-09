"""API routes for AH Oracle.

Reads the hand-maintained recipes.json / items.json from ahoracle/api/
and serves the endpoints consumed by the Nuxt frontend.
"""
import time
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import cast, func, or_, select, text, String
from sqlalchemy.orm import Session

from ahoracle.models import (
    DimItem,
    DimRealm,
    LiveAuctionBook,
    MarketDaily,
    ScanLog,
)
from ahoracle.api.deps import get_db, get_realm
from ahoracle import crafting, dmf, market
from ahoracle.export import realm_export
from ahoracle.realms import find_realm

router = APIRouter()


def _realm_json(r: DimRealm) -> dict:
    return {"realm_id": r.realm_id, "region": r.region, "name": r.name,
            "slug": r.slug, "flavor": r.flavor}



# ─────────────────────────────────────────────────────────────────────────────
# Crafting (see ahoracle/crafting.py)
# ─────────────────────────────────────────────────────────────────────────────
@router.get("/consumables")
def get_consumables(
    faction: str = "Horde",
    crafts: int = Query(1, ge=1, le=1000),
    realm: DimRealm = Depends(get_realm),
    db: Session = Depends(get_db),
):
    """Raid consumables: craft cost from cheapest reagent sources vs. selling price."""
    cat = crafting.catalog(db, realm.flavor)
    rs = [cat.by_output[i] for i in crafting.CONSUMABLE_IDS if i in cat.by_output]
    return crafting.price_recipes(db, realm.realm_id, faction, rs, crafts, cat)


@router.get("/professions")
def get_professions(
    faction: str = "Horde",
    profession: str = "Alchemy",
    crafts: int = Query(1, ge=1, le=1000),
    realm: DimRealm = Depends(get_realm),
    db: Session = Depends(get_db),
):
    """Every recipe of one profession that makes an item, priced for this realm/faction."""
    cat = crafting.catalog(db, realm.flavor)
    if profession not in cat.professions():
        raise HTTPException(404, f"Unknown profession; one of {cat.professions()}")
    rs = sorted((r for r in cat.recipes.values() if r["profession"] == profession),
                key=lambda r: (r["skill"], r["name"]))
    return {"professions": cat.professions(),
            "recorded": sum(1 for r in cat.recipes.values() if r.get("captured")),
            "recipes": crafting.price_recipes(db, realm.realm_id, faction, rs, crafts, cat)}


@router.get("/arbitrage")
def get_arbitrage(
    direction: str = "ally_to_horde",
    min_listings: int = Query(2, ge=1, le=50),
    limit: int = Query(100, ge=1, le=500),
    realm: DimRealm = Depends(get_realm),
    db: Session = Depends(get_db),
):
    """Buy the cheapest stacks on one faction's AH, resell under the other's lowest ask.

    Profit is per unit after the destination AH's cut, over the units cheaper than
    the resale price; only items with `min_listings`+ competing listings on the
    destination count, so a lone overpriced stack doesn't look like an opportunity.
    """
    src_f, dst_f = ("Alliance", "Horde") if direction == "ally_to_horde" else ("Horde", "Alliance")
    src, dst = crafting.Book(db, realm.realm_id, src_f), crafting.Book(db, realm.realm_id, dst_f)
    cut = crafting.AH_CUT[dst_f]
    rows = []
    for item_id, dst_rows in dst.listings.items():
        if len(dst_rows) < min_listings or item_id not in src.listings:
            continue
        sell = dst_rows[0][0] - 1                       # undercut by 1c
        net = sell * (1 - cut)
        units = cost = 0
        for price, stack in src.listings[item_id]:
            if price >= net:
                break
            units += stack
            cost += price * stack
        if not units:
            continue
        profit = int(net * units - cost)
        rows.append({"item_id": item_id, "buy_price": src.listings[item_id][0][0], "sell_price": sell,
                     "qty_available": units, "cost": cost, "total_profit": profit,
                     "roi": round(profit / cost * 100, 1), "dst_listings": len(dst_rows),
                     "dst_supply": dst.supply(item_id)})
    rows.sort(key=lambda r: r["total_profit"], reverse=True)
    rows = rows[:limit]
    names = market.item_names(db, [r["item_id"] for r in rows])
    for r in rows:
        r["item_name"] = names[r["item_id"]]
    return {"from": src_f, "to": dst_f, "ah_cut": cut, "items": rows}

# ─────────────────────────────────────────────────────────────────────────────
# Routes
# ─────────────────────────────────────────────────────────────────────────────
@router.get("/health")
def health_check(db: Session = Depends(get_db)):
    scans = db.scalar(select(func.count()).select_from(ScanLog)) or 0
    items = db.scalar(select(func.count()).select_from(DimItem)) or 0
    live = db.scalar(select(func.count()).select_from(LiveAuctionBook)) or 0
    realms = db.scalar(select(func.count()).select_from(DimRealm)) or 0
    return {
        "realms": realms,
        "scans": scans,
        "items": items,
        "live": live,
        "recipes": len(crafting.recipes()),
    }


@router.get("/realms")
def list_realms(db: Session = Depends(get_db)):
    """Every realm with data, with last scan time per faction (data freshness)."""
    last: dict[int, dict] = defaultdict(dict)
    for realm_id, faction, ts, n in db.execute(
        select(ScanLog.realm_id, ScanLog.faction, func.max(ScanLog.scan_timestamp),
               func.count()).group_by(ScanLog.realm_id, ScanLog.faction)
    ):
        last[realm_id][faction] = {"last_scan": int(ts), "scans": int(n)}
    realms = list(db.scalars(select(DimRealm).order_by(DimRealm.region, DimRealm.name)))
    members: dict[int, list[str]] = defaultdict(list)
    for r in realms:
        if r.market_realm_id:
            members[r.market_realm_id].append(r.name)
    out = []
    for r in realms:
        if r.market_realm_id:
            continue  # a connected realm: listed under its cluster's market realm
        factions = last.get(r.realm_id, {})
        out.append({**_realm_json(r), "connected": sorted(members.get(r.realm_id, [])),
                    "factions": factions,
                    "last_scan": max((f["last_scan"] for f in factions.values()), default=0)})
    out.sort(key=lambda x: x["last_scan"], reverse=True)
    return out


@router.get("/last_scan")
def get_last_scan(realm: DimRealm = Depends(get_realm), db: Session = Depends(get_db)):
    stmt = (
        select(ScanLog.faction, func.max(ScanLog.scan_timestamp))
        .where(ScanLog.realm_id == realm.realm_id)
        .group_by(ScanLog.faction)
    )
    out = {"Horde": 0, "Alliance": 0, "Neutral": 0, "realm": _realm_json(realm)}
    for faction, ts in db.execute(stmt):
        if faction in out:
            out[faction] = int(ts or 0)
    return out


@router.get("/auctions")
def get_auctions(
    faction: str = "Horde",
    page: int = 1,
    per_page: int = 200,
    q: str = "",
    realm: DimRealm = Depends(get_realm),
    db: Session = Depends(get_db),
):
    base = select(
        LiveAuctionBook.item_id,
        func.min(LiveAuctionBook.item_name).label("item_name"),
        func.count().label("num_listings"),
        func.sum(LiveAuctionBook.stack_size).label("total_quantity"),
        func.min(LiveAuctionBook.unit_buyout_price).label("min_price"),
        func.max(LiveAuctionBook.unit_buyout_price).label("max_price"),
    ).where(LiveAuctionBook.realm_id == realm.realm_id, LiveAuctionBook.faction == faction)

    if q:
        q_like = f"%{q}%"
        base = base.where(
            or_(
                LiveAuctionBook.item_name.ilike(q_like),
                cast(LiveAuctionBook.item_id, String).like(q_like),
            )
        )

    base = base.group_by(LiveAuctionBook.item_id)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.execute(
        base.order_by(func.count().desc())
        .limit(per_page)
        .offset(max(0, page - 1) * per_page)
    ).all()

    items = []
    for r in rows:
        items.append({
            "item_id": int(r.item_id),
            "item_name": r.item_name
                        or market._FALLBACK.get(int(r.item_id), f"Item #{r.item_id}"),
            "num_listings": int(r.num_listings),
            "total_quantity": int(r.total_quantity or 0),
            "min_price": int(r.min_price or 0),
            "max_price": int(r.max_price or 0),
        })
    return {"page": page, "per_page": per_page, "total": total, "items": items,
            "realm": _realm_json(realm)}


@router.get("/items/{item_id}/history")
def item_history(
    item_id: int,
    realm: DimRealm = Depends(get_realm),
    db: Session = Depends(get_db),
):
    stmt = (
        select(MarketDaily)
        .where(MarketDaily.item_id == item_id, MarketDaily.realm_id == realm.realm_id)
        .order_by(MarketDaily.day)
    )
    time_map: dict[int, dict] = {}
    for h in db.scalars(stmt):
        t = h.day * 1000
        b = time_map.setdefault(t, {"time": t})
        f = h.faction
        # Days filled from other addons' price points only know the min buyout.
        b[f"{f}Price"] = h.market_value if h.market_value is not None else h.min_buyout
        b[f"{f}MinBuyout"] = h.min_buyout
        b[f"{f}Source"] = h.source or "scan"
        b[f"{f}Supply"] = h.supply
        b[f"{f}Sold"] = h.sold_units
        b[f"{f}Unknown"] = h.unknown_units
        # Units that left the AH without being reposted: sold, cancelled or expired.
        b[f"{f}Volume"] = (h.sold_units or 0) + (h.unknown_units or 0)

    listing_stmt = (
        select(LiveAuctionBook)
        .where(LiveAuctionBook.item_id == item_id, LiveAuctionBook.realm_id == realm.realm_id)
        .order_by(LiveAuctionBook.unit_buyout_price, LiveAuctionBook.stack_size)
    )
    listings = list(db.scalars(listing_stmt))

    depth_by_faction: dict[str, list[dict]] = {}
    for row in listings:
        bucket = depth_by_faction.setdefault(row.faction, [])
        bucket.append({"price": row.unit_buyout_price,
                       "stack_size": row.stack_size})
    for bucket in depth_by_faction.values():
        cumulative = 0
        for entry in bucket:
            cumulative += entry["stack_size"]
            entry["cumulative_units"] = cumulative

    item = db.get(DimItem, item_id)
    return {
        "realm": _realm_json(realm),
        "item": {
            "item_id": item_id,
            "item_name": (item.item_name if item and item.item_name else None)
                         or market._FALLBACK.get(item_id, f"Item #{item_id}"),
        },
        "history": list(time_map.values()),
        "depth": depth_by_faction,
        "listings": [
            {
                "faction": l.faction,
                "seller": l.seller,
                "stack_size": l.stack_size,
                "unit_buyout_price": l.unit_buyout_price,
                "time_left": l.time_left,
            }
            for l in listings
        ],
    }


@router.get("/v1/realms/{region}/{slug}/export")
def realm_price_export(region: str, slug: str, db: Session = Depends(get_db)):
    """Compact per-realm price table, the data behind the addon's tooltips.

    items: {item_id: [market, min_buyout, avg7, sold14, day]} per faction;
    see ahoracle/export.py for field definitions.
    """
    realm = find_realm(db, region, slug)
    if realm is None:
        raise HTTPException(404, f"Unknown realm {region}/{slug}; see /realms")
    return realm_export(db, realm)


# ─────────────────────────────────────────────────────────────────────────────
# Terminal: market analytics (see ahoracle/market.py)
# ─────────────────────────────────────────────────────────────────────────────
@router.get("/v1/items/search")
def search(q: str = "", limit: int = 8, db: Session = Depends(get_db)):
    return market.search_items(db, q, max(1, min(limit, 25)))


@router.get("/v1/market/overview")
def market_overview(realm: DimRealm = Depends(get_realm), db: Session = Depends(get_db)):
    return {"realm": _realm_json(realm), "factions": market.overview(db, realm.realm_id)}


@router.get("/v1/market/movers")
def market_movers(faction: str = "Horde", window: int = 30, limit: int = 10,
                  realm: DimRealm = Depends(get_realm), db: Session = Depends(get_db)):
    return market.movers(db, realm.realm_id, faction, max(3, min(window, 60)), max(1, min(limit, 50)))


@router.get("/v1/market/indices")
def market_indices(faction: str = "Horde", days: int = 90,
                   realm: DimRealm = Depends(get_realm), db: Session = Depends(get_db)):
    return market.all_indices(db, realm.realm_id, faction, max(7, min(days, 365)))


@router.get("/v1/market/quotes")
def market_quotes(items: str = "", faction: str = "Horde",
                  realm: DimRealm = Depends(get_realm), db: Session = Depends(get_db)):
    """items: comma-separated item IDs (max 100). For watchlists."""
    ids = [int(x) for x in items.split(",") if x.strip().isdigit()][:100]
    return market.quotes(db, realm.realm_id, faction, ids)


@router.get("/v1/market/index")
def market_custom_index(items: str, faction: str = "Horde", days: int = 90, label: str = "Custom index",
                        realm: DimRealm = Depends(get_realm), db: Session = Depends(get_db)):
    """A user-defined basket index. items: "itemID:qty,itemID:qty" (max 40 items)."""
    basket = {}
    for part in items.split(","):
        item_id, _, qty = part.strip().partition(":")
        if item_id.isdigit():
            basket[int(item_id)] = max(1, min(int(qty) if qty.isdigit() else 1, 10_000))
    if not basket or len(basket) > 40:
        raise HTTPException(422, "items must list 1-40 entries like 13510:1,13446:4")
    names = market.item_names(db, basket)
    return market.basket_index(db, realm.realm_id, faction, {i: (names[i], q) for i, q in basket.items()},
                               max(7, min(days, 365)), key="custom", label=label[:60])


@router.get("/v1/market/dmf")
def market_dmf(faction: str = "Horde", days: int = 180, limit: int = 25,
               realm: DimRealm = Depends(get_realm), db: Session = Depends(get_db)):
    """Darkmoon Faire: where it is, when the next one opens, and how each item's
    price and sales move in Faire weeks vs. the weeks around them."""
    return dmf.effect(db, realm.realm_id, faction, max(35, min(days, 730)), limit=max(1, min(limit, 100)))
