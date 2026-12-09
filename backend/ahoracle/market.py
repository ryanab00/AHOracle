"""Market analytics for the terminal UI: quotes, movers, indices, overview.

Prices here are the **ask**: the lowest unit buyout of the day. Every source
provides it (full scans and other addons' price points alike), so a series
doesn't jump when the data source changes from day to day. Market value is
reported alongside where it exists.
"""
from __future__ import annotations

import json
import statistics
import time
from collections import defaultdict
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .baskets import INDEX_FILL_DAYS, INDEX_MIN_COVERAGE, INDICES
from .models import FACTIONS, DimItem, LiveAuctionBook, MarketDaily, ScanLog

DAY = 86400
MOVER_FRESH_DAYS = 4     # an item's latest price must be this recent to count as a mover
MOVER_NOISE_FLOOR = 0.05  # moves are measured against at least 5% of the price

_FALLBACK_FILE = Path(__file__).parent / "api" / "items.json"
_FALLBACK = ({int(k): v for k, v in json.loads(_FALLBACK_FILE.read_text(encoding="utf-8")).items()}
             if _FALLBACK_FILE.exists() else {})


def item_names(session: Session, ids) -> dict[int, str]:
    ids = list({int(i) for i in ids})
    names = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        names.update(dict(session.execute(
            select(DimItem.item_id, DimItem.item_name).where(DimItem.item_id.in_(chunk))).all()))
    return {i: names.get(i) or _FALLBACK.get(i) or f"Item #{i}" for i in ids}


def search_items(session: Session, q: str, limit: int = 8) -> list[dict]:
    """Name/ID lookup for the command bar: exact, then prefix, then substring."""
    q = (q or "").strip()
    if not q:
        return []
    if q.isdigit():
        return [{"item_id": int(q), "item_name": item_names(session, [int(q)])[int(q)]}]
    rows = session.execute(
        select(DimItem.item_id, DimItem.item_name)
        .where(DimItem.item_name.ilike(f"%{q}%")).limit(200)
    ).all()
    ql = q.lower()
    rows = sorted(rows, key=lambda r: (r.item_name.lower() != ql,
                                       not r.item_name.lower().startswith(ql),
                                       len(r.item_name), r.item_name))
    return [{"item_id": r.item_id, "item_name": r.item_name} for r in rows[:limit]]


def newest_day(session: Session, realm_id: int, faction: str) -> int | None:
    return session.scalar(
        select(func.max(MarketDaily.day))
        .where(MarketDaily.realm_id == realm_id, MarketDaily.faction == faction))


def _series(session: Session, realm_id: int, faction: str, since: int,
            item_ids=None) -> dict[int, list[tuple[int, int, int | None, int, int]]]:
    """{item: [(day, ask, market, supply, listings), ...]} ascending, priced days only.

    listings is 0 on days filled from other addons' price points."""
    stmt = (select(MarketDaily.item_id, MarketDaily.day, MarketDaily.min_buyout,
                   MarketDaily.market_value, MarketDaily.supply, MarketDaily.listings)
            .where(MarketDaily.realm_id == realm_id, MarketDaily.faction == faction,
                   MarketDaily.day >= since)
            .order_by(MarketDaily.item_id, MarketDaily.day))
    if item_ids is not None:
        stmt = stmt.where(MarketDaily.item_id.in_(list(item_ids)))
    out: dict[int, list] = defaultdict(list)
    for item_id, day, ask, market, supply, listings in session.execute(stmt):
        ask = ask or market
        if ask:
            out[item_id].append((day, int(ask), market, supply or 0, listings or 0))
    return out


def _value_at_or_before(points, day: int, max_age_days: int) -> int | None:
    """The latest price on or before `day`, if it is at most `max_age_days` old."""
    best = None
    for d, ask, *_ in points:
        if d <= day:
            best = (d, ask)
        else:
            break
    if best and day - best[0] <= max_age_days * DAY:
        return best[1]
    return None


def _pct(new, old):
    return round((new - old) / old * 100, 2) if new is not None and old else None


# ─── Quotes (watchlists, item header) ────────────────────────────────────

def quotes(session: Session, realm_id: int, faction: str, item_ids: list[int],
           spark_days: int = 30) -> list[dict]:
    newest = newest_day(session, realm_id, faction)
    names = item_names(session, item_ids)
    if newest is None:
        return [{"item_id": i, "item_name": names[i], "ask": None} for i in item_ids]
    series = _series(session, realm_id, faction, newest - spark_days * DAY, item_ids)
    out = []
    for i in item_ids:
        pts = series.get(i, [])
        q = {"item_id": i, "item_name": names[i], "ask": None, "market": None, "supply": None,
             "day": None, "change_1d": None, "change_7d": None, "spark": []}
        if pts:
            day, ask, market, supply, _ = pts[-1]
            q.update(ask=ask, market=market, supply=supply, day=day,
                     change_1d=_pct(ask, _value_at_or_before(pts[:-1], day - DAY, 3)),
                     # Sparse scans rarely land exactly a week apart; accept the
                     # newest price from 7-14 days back.
                     change_7d=_pct(ask, _value_at_or_before(pts, day - 7 * DAY, 7)),
                     spark=[[d, a] for d, a, *_ in pts])
        out.append(q)
    return out


# ─── Movers ──────────────────────────────────────────────────────────────

def movers(session: Session, realm_id: int, faction: str, window: int = 30,
           limit: int = 10, min_days: int = 4, min_price: int = 100,
           min_listings: int = 3) -> dict:
    """Biggest moves of each item's latest ask against its own recent range.

    Robust on purpose, because thin markets are noisy: the baseline is the
    median of the prior `window` days and the z-score uses the median absolute
    deviation, so one odd day can't skew either. Only liquid items count: the
    latest day must be a full scan with at least `min_listings` competing
    listings, and the item must typically have that many (one seller's lone
    stack can sit at any price and means nothing). Ranked by percent change
    among items that moved more than one robust sigma.
    """
    newest = newest_day(session, realm_id, faction)
    if newest is None:
        return {"as_of": None, "gainers": [], "losers": []}
    series = _series(session, realm_id, faction, newest - (window + MOVER_FRESH_DAYS) * DAY)
    rows = []
    for item_id, pts in series.items():
        day, ask, _, supply, listings = pts[-1]
        # Each item's move is its latest price vs. the window before it; skip
        # items not seen recently (sparse price-point days set `newest`).
        window_pts = [p for p in pts if day - window * DAY <= p[0] < day]
        prior = [a for _, a, *_ in window_pts]
        if day < newest - MOVER_FRESH_DAYS * DAY or len(prior) < min_days - 1:
            continue
        # Price-point days (and pre-v2 history) have no listing counts (0);
        # judge typical liquidity on the days that do.
        counts = [n for *_, n in window_pts if n]
        if listings < min_listings or (counts and statistics.median(counts) < min_listings):
            continue
        base = statistics.median(prior)
        if base < min_price:
            continue
        # Robust sigma, floored at 5% of the price: a flat history (MAD 0)
        # shouldn't make every tiny tick look significant.
        mad = statistics.median(abs(a - base) for a in prior) * 1.4826
        spread = max(mad, base * MOVER_NOISE_FLOOR)
        z = (ask - base) / spread
        rows.append({"item_id": item_id, "ask": ask, "baseline": int(base), "supply": supply,
                     "listings": listings,
                     "change_pct": _pct(ask, base), "z": round(z, 2), "days": len(prior) + 1})
    names = item_names(session, [r["item_id"] for r in rows])
    for r in rows:
        r["item_name"] = names[r["item_id"]]
    gainers = sorted((r for r in rows if r["z"] >= 1), key=lambda r: -r["change_pct"])[:limit]
    losers = sorted((r for r in rows if r["z"] <= -1), key=lambda r: r["change_pct"])[:limit]
    return {"as_of": newest, "window_days": window, "gainers": gainers, "losers": losers}


# ─── Indices ─────────────────────────────────────────────────────────────

def index_series(session: Session, realm_id: int, faction: str, key: str, days: int = 90) -> dict:
    """One of the built-in indices (baskets.INDICES)."""
    b = INDICES[key]
    return basket_index(session, realm_id, faction, b["items"], days,
                        key=key, label=b["label"], description=b["description"])


def basket_index(session: Session, realm_id: int, faction: str, items: dict[int, tuple[str, int]],
                 days: int = 90, key: str = "custom", label: str = "Custom index",
                 description: str = "") -> dict:
    """A chain-linked basket index, base 100 on its first day.

    Each day's change is measured only over basket items priced on both that
    day and the previous one (Σ q·p_t / Σ q·p_{t-1}), then compounded. Items
    dropping in or out of coverage therefore can't move the index; only real
    price changes do. `cost` is the basket's gold cost that day over the items
    that were priced.
    """
    newest = newest_day(session, realm_id, faction)
    result = {"key": key, "label": label, "description": description,
              "points": [], "latest": None, "cost": None, "change_7d": None, "change_30d": None,
              "items": []}
    if newest is None:
        return result
    start = newest - days * DAY
    series = _series(session, realm_id, faction, start - INDEX_FILL_DAYS * DAY, items.keys())

    level, prev = None, None
    for day in range(start, newest + DAY, DAY):
        prices = {i: p for i in items
                  if (p := _value_at_or_before(series.get(i, []), day, INDEX_FILL_DAYS)) is not None}
        coverage = len(prices) / len(items)
        if coverage < INDEX_MIN_COVERAGE:
            continue
        if level is None:
            level = 100.0
        else:
            common = prices.keys() & prev.keys()
            before = sum(prev[i] * items[i][1] for i in common)
            after = sum(prices[i] * items[i][1] for i in common)
            if before:
                level *= after / before
        prev = prices
        result["points"].append({"day": day, "level": round(level, 2),
                                 "cost": sum(p * items[i][1] for i, p in prices.items()),
                                 "coverage": round(coverage, 2)})

    pts = result["points"]
    if pts:
        last = pts[-1]
        result["latest"], result["cost"] = last["level"], last["cost"]

        def ago(n):
            older = [p for p in pts if p["day"] <= last["day"] - n * DAY]
            return older[-1]["level"] if older else None
        result["change_7d"] = _pct(last["level"], ago(7))
        result["change_30d"] = _pct(last["level"], ago(30))

    for item_id, (name, qty) in items.items():
        ask = _value_at_or_before(series.get(item_id, []), newest, INDEX_FILL_DAYS)
        result["items"].append({"item_id": item_id, "item_name": name, "qty": qty, "ask": ask,
                                "cost": ask * qty if ask is not None else None})
    total = sum(i["cost"] or 0 for i in result["items"])
    for i in result["items"]:
        i["share"] = round(i["cost"] / total * 100, 1) if total and i["cost"] else None
    return result


def all_indices(session: Session, realm_id: int, faction: str, days: int = 90) -> list[dict]:
    return [index_series(session, realm_id, faction, key, days) for key in INDICES]


# ─── Overview ────────────────────────────────────────────────────────────

def overview(session: Session, realm_id: int) -> dict:
    """Size of each faction's AH right now (from the latest full scan)."""
    book = {
        f: {"listings": int(n), "items": int(items), "units": int(units or 0),
            "market_cap": int(cap or 0), "sellers": int(sellers)}
        for f, n, items, units, cap, sellers in session.execute(
            select(LiveAuctionBook.faction, func.count(), func.count(func.distinct(LiveAuctionBook.item_id)),
                   func.sum(LiveAuctionBook.stack_size),
                   func.sum(LiveAuctionBook.stack_size * LiveAuctionBook.unit_buyout_price),
                   func.count(func.distinct(LiveAuctionBook.seller)))
            .where(LiveAuctionBook.realm_id == realm_id).group_by(LiveAuctionBook.faction))
    }
    scans = dict(session.execute(
        select(ScanLog.faction, func.max(ScanLog.scan_timestamp))
        .where(ScanLog.realm_id == realm_id).group_by(ScanLog.faction)).all())
    out = {}
    for f in sorted(set(book) | set(scans)):
        out[f] = {**book.get(f, {"listings": 0, "items": 0, "units": 0, "market_cap": 0, "sellers": 0}),
                  "last_scan": int(scans.get(f) or 0),
                  "newest_day": newest_day(session, realm_id, f)}
    return out


# ─── Data health ─────────────────────────────────────────────────────────

FRESH_HOURS = 26     # one scan a day, with slack
STALE_HOURS = 72


def health(session: Session, realm_id: int, now: int | None = None, days: int = 30) -> dict:
    """How fresh and complete each faction's data is, and what to scan next."""
    now = int(now or time.time())
    since = (now // DAY - days + 1) * DAY
    book = overview(session, realm_id)
    scans = session.execute(
        select(ScanLog.faction, ScanLog.scan_timestamp, ScanLog.contributor_id, ScanLog.addon_version)
        .where(ScanLog.realm_id == realm_id, ScanLog.scan_timestamp >= since)).all()
    points = session.execute(
        select(MarketDaily.faction, MarketDaily.day).distinct()
        .where(MarketDaily.realm_id == realm_id, MarketDaily.day >= since, MarketDaily.source != "scan")).all()
    info = dict(session.execute(
        select(LiveAuctionBook.faction, func.count(func.distinct(LiveAuctionBook.item_id)))
        .join(DimItem, DimItem.item_id == LiveAuctionBook.item_id)
        .where(LiveAuctionBook.realm_id == realm_id, DimItem.item_class.is_not(None))
        .group_by(LiveAuctionBook.faction)).all())

    factions, suggestions = [], []
    for f in FACTIONS:
        b = book.get(f, {})
        last = b.get("last_scan") or 0
        age = (now - last) / 3600 if last else None
        status = ("none" if age is None else "fresh" if age <= FRESH_HOURS
                  else "stale" if age <= STALE_HOURS else "old")
        mine = [s for s in scans if s.faction == f]
        items = b.get("items", 0)
        factions.append({
            "faction": f, "status": status, "last_scan": last or None,
            "age_hours": round(age, 1) if age is not None else None,
            "listings": b.get("listings", 0), "items": items,
            "scans": len(mine), "contributors": len({s.contributor_id for s in mine if s.contributor_id}),
            "scan_days": sorted({s.scan_timestamp // DAY * DAY for s in mine}),
            "price_point_days": sorted({d for pf, d in points if pf == f}),
            "items_with_info": info.get(f, 0),
        })
        # Neutral is optional: only nag about it once someone has scanned it.
        if status != "fresh" and (f != "Neutral" or last):
            what = "has never been scanned" if status == "none" else f"was last scanned {round(age / 24, 1)} days ago"
            suggestions.append({"faction": f, "priority": 1 if status in ("none", "old") else 2,
                                "text": f"The {f} AH {what}. A full scan there refreshes every price."})
        if items and info.get(f, 0) < items * 0.5:
            suggestions.append({"faction": f, "priority": 3,
                                "text": f"Most {f} items have no category yet. Scanning with addon 1.7 or newer "
                                        "fills in categories, quality and level for the AH filters."})
    versions = sorted({s.addon_version for s in scans if s.addon_version})
    return {"as_of": now, "window_days": days, "since": since, "factions": factions,
            "addon_versions": versions, "suggestions": sorted(suggestions, key=lambda s: s["priority"])}


# ─── Risk flags ──────────────────────────────────────────────────────────

CONTROL_SHARE = 0.7      # one seller holding this share of units "controls" the supply
SPIKE, DIP = 1.5, 0.6    # ask vs. its 14-day median


def risk_flags(session: Session, realm_id: int, faction: str, item_ids) -> dict[int, list[dict]]:
    """Warnings per item from the current listings and recent prices.

    control  one seller holds most of the units (they can set the price)
    spike    the ask is well above its 14-day median (a reset or a shortage)
    dip      well below it (a deal, or someone dumping)
    thin     two listings or fewer (one buyout moves the price)
    """
    ids = list({int(i) for i in item_ids})
    if not ids:
        return {}
    units: dict[int, dict] = defaultdict(lambda: defaultdict(int))
    listings: dict[int, int] = defaultdict(int)
    for item_id, seller, stack in session.execute(
            select(LiveAuctionBook.item_id, LiveAuctionBook.seller, LiveAuctionBook.stack_size)
            .where(LiveAuctionBook.realm_id == realm_id, LiveAuctionBook.faction == faction,
                   LiveAuctionBook.item_id.in_(ids))):
        units[item_id][seller] += stack
        listings[item_id] += 1
    newest = newest_day(session, realm_id, faction)
    series = _series(session, realm_id, faction, newest - 15 * DAY, ids) if newest else {}
    out: dict[int, list[dict]] = {}
    for i in ids:
        flags = []
        by_seller = units.get(i) or {}
        total = sum(by_seller.values())
        known = {s: n for s, n in by_seller.items() if s}
        if total and len(by_seller) > 0 and sum(known.values()) >= total / 2:
            top = max(known.values())
            if top / total >= CONTROL_SHARE and total > 1:
                n = len(known)
                flags.append({"code": "control", "text": (
                    "One seller has every listing" if n == 1 else
                    f"One seller holds {round(top / total * 100)}% of the {total} units listed")})
        pts = series.get(i, [])
        if len(pts) >= 5 and pts[-1][0] == newest:
            base = statistics.median(a for _, a, *_ in pts[:-1])
            ask = pts[-1][1]
            if base and ask >= base * SPIKE:
                flags.append({"code": "spike", "text": f"Ask is {round((ask / base - 1) * 100)}% above its 14-day median"})
            elif base and ask <= base * DIP:
                flags.append({"code": "dip", "text": f"Ask is {round((1 - ask / base) * 100)}% below its 14-day median"})
        if 0 < listings.get(i, 0) <= 2:
            flags.append({"code": "thin", "text": f"Only {listings[i]} listing{'s' if listings[i] > 1 else ''}"})
        if flags:
            out[i] = flags
    return out
