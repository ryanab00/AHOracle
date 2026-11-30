"""WoW Forever markets served live from the Blizzard API, never stored.

Blizzard keeps the current auction house snapshot for us, so a Forever market
is an in-memory SQLite database with the same tables as the real one, filled
from the API when someone views it and refreshed when Blizzard publishes a new
snapshot (about hourly). Every read route, the crafting maths and the analyst
then work on it unchanged. Only Classic Era, which has no API, is stored.

What that means for Forever:
  - order books, prices, supply, crafting and arbitrage are live
  - there is no price history beyond what this server has seen since it
    loaded the market; sales are counted between snapshots by auction ID

Markets: one per region and ruleset. Forever has no realms; each region runs
one megaserver per ruleset (Normal, PvP, RP, RP-PvP, later Hardcore), each with
an Alliance, Horde and Blackwater (stored as Neutral) auction house.

The API lists every house under every ruleset, so the house -> ruleset map
below is the community's (Erorus on the Blizzard API forum, and goldsmith); it
matches the data (the Hardcore set is the empty one).
"""
from __future__ import annotations

import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field

from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from . import blizzard
from .models import Base, CapturedRecipe, DimItem, DimRealm, ScanLog
from .pipeline import classify_vanish, item_stats, merge_daily
from .realms import FOREVER_MARKET, slugify

RULESET_IDS = {"PvP": 1, "Normal": 2, "RP": 3, "Hardcore": 4, "RP-PvP": 15}
HOUSES = {   # ruleset -> faction -> auction house id
    "PvP":      {"Alliance": 110, "Horde": 113, "Neutral": 116},
    "Normal":   {"Alliance": 111, "Horde": 114, "Neutral": 117},
    "Hardcore": {"Alliance": 112, "Horde": 115, "Neutral": 118},
    "RP":       {"Alliance": 119, "Horde": 120, "Neutral": 121},
    "RP-PvP":   {"Alliance": 123, "Horde": 124, "Neutral": 125},
}
REGIONS = ("US", "EU")
# Hardcore's houses are empty until it opens; add it here then.
OPEN_RULESETS = tuple(os.getenv("AHORACLE_FOREVER_RULESETS", "Normal,PvP,RP,RP-PvP").split(","))

REFRESH_SECONDS = 300      # how often to ask Blizzard whether a snapshot changed
# A busy market is ~500 MB in memory; Vercel functions get 2 GB.
MAX_MARKETS = int(os.getenv("AHORACLE_LIVE_MARKETS", "2"))
FACTIONS = ("Alliance", "Horde", "Neutral")


@dataclass(frozen=True)
class MarketKey:
    region: str
    ruleset: str

    @property
    def name(self) -> str:
        return f"{FOREVER_MARKET} {self.ruleset}"

    @property
    def slug(self) -> str:
        return slugify(self.name)

    @property
    def realm_id(self) -> int:
        """Stable ids well clear of stored realms', so the site can key on them."""
        return 900_000 + REGIONS.index(self.region) * 100 + list(HOUSES).index(self.ruleset)


def markets() -> list[MarketKey]:
    return [MarketKey(r, rs) for r in REGIONS for rs in OPEN_RULESETS if rs in HOUSES]


def find(region: str | None, slug: str | None) -> MarketKey | None:
    """The live market for ?region=&realm=, if it is one."""
    if not slug or not blizzard.credentials():
        return None
    hits = [m for m in markets() if m.slug == slugify(slug)
            and (not region or m.region == str(region).upper())]
    return hits[0] if len(hits) == 1 else None


def realm_json(m: MarketKey, last_scan: int = 0) -> dict:
    return {"realm_id": m.realm_id, "region": m.region, "name": m.name, "slug": m.slug,
            "flavor": "forever", "connected": [], "factions": {}, "last_scan": last_scan, "live": True}


# ─── One market ──────────────────────────────────────────────────────────

@dataclass
class _Side:
    """One faction's house as last loaded."""
    ts: int = 0
    checked: float = 0.0
    auctions: dict = field(default_factory=dict)   # auction id -> (item, qty, unit, time_left)


class LiveMarket:
    def __init__(self, key: MarketKey, client: blizzard.Client, names_from: Engine | None = None):
        self.key, self.client = key, client
        self.engine = create_engine("sqlite://", poolclass=StaticPool,
                                    connect_args={"check_same_thread": False})
        Base.metadata.create_all(self.engine)
        self.sides = {f: _Side() for f in FACTIONS}
        self.lock = threading.Lock()
        with Session(self.engine) as s:
            s.add(DimRealm(realm_id=key.realm_id, region=key.region, name=key.name, slug=key.slug,
                           flavor="forever", first_seen=int(time.time())))
            s.commit()
        if names_from is not None:
            self._copy_reference_data(names_from)

    def _copy_reference_data(self, src: Engine) -> None:
        """Item names and recorded Forever recipes from the stored DB (metadata, not market data)."""
        try:
            with Session(src) as s:
                items = s.execute(select(DimItem.item_id, DimItem.item_name)
                                  .where(DimItem.item_name.is_not(None))).all()
                recipes = [{c.name: getattr(r, c.name) for c in CapturedRecipe.__table__.columns}
                           for r in s.scalars(select(CapturedRecipe).where(CapturedRecipe.flavor == "forever"))]
        except Exception:   # stored DB down: names fall back to items.json
            return
        with self.engine.begin() as conn:
            if items:
                conn.execute(DimItem.__table__.insert(), [{"item_id": i, "item_name": n} for i, n in items])
            if recipes:
                conn.execute(CapturedRecipe.__table__.insert(), recipes)

    def ensure(self, factions=FACTIONS) -> None:
        """Make sure these factions are loaded and no older than Blizzard's latest."""
        with self.lock:
            for f in factions:
                side = self.sides[f]
                if side.ts and time.time() - side.checked < REFRESH_SECONDS:
                    continue
                self._refresh(f, side)

    def _refresh(self, faction: str, side: _Side) -> None:
        hid = HOUSES[self.key.ruleset][faction]
        house = blizzard.House(self.key.region, hid, f"{faction} Auction House",
                               f"/data/wow/ruleset/{RULESET_IDS[self.key.ruleset]}/auctions/{hid}")
        try:
            snap = self.client.snapshot(house, since=side.ts or None)
        except (blizzard.BlizzardError, OSError):
            if side.ts:          # keep serving the last snapshot
                side.checked = time.time()
                return
            raise
        side.checked = time.time()
        if snap is None:
            return
        ts, raw = snap
        auctions = {}
        for a in raw:
            l = blizzard.to_listing(a)
            if l and "id" in a:
                auctions[int(a["id"])] = (l["item_id"], l["stack_size"], l["unit_buyout_price"], l["time_left"])
        self._load(faction, ts, auctions, side)

    def _load(self, faction: str, ts: int, auctions: dict, side: _Side) -> None:
        rid = self.key.realm_id
        events = []
        if side.ts:   # sales since the last snapshot, by auction id
            gap = ts - side.ts
            for aid, (item, qty, unit, tl) in side.auctions.items():
                if aid not in auctions:
                    events.append({"item_id": item, "quantity": qty, "unit_price": unit,
                                   "disappearance_type": classify_vanish(tl, gap)})
        listings = [{"item_id": i, "stack_size": q, "unit_buyout_price": p, "time_left": t}
                    for i, q, p, t in auctions.values()]
        raw = self.engine.raw_connection()
        try:
            cur = raw.cursor()
            cur.execute("DELETE FROM live_auction_book WHERE realm_id = ? AND faction = ?", (rid, faction))
            cur.executemany(
                "INSERT INTO live_auction_book (realm_id, faction, scan_timestamp, item_id, stack_size,"
                " unit_buyout_price, time_left) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(rid, faction, ts, i, q, p, t) for i, q, p, t in auctions.values()])
            raw.commit()
        finally:
            raw.close()
        with Session(self.engine) as s:
            merge_daily(s, rid, faction, ts, item_stats(listings), events)
            s.add(ScanLog(realm_id=rid, faction=faction, scan_timestamp=ts, listing_count=len(listings),
                          dropped_count=0, vanished_count=len(events), ingested_at=int(time.time()),
                          client_interface=blizzard.FLAVOR_INTERFACE, addon_version="blizzard-api"))
            s.commit()
        side.ts, side.auctions = ts, auctions


# ─── Cache of markets ────────────────────────────────────────────────────

_markets: OrderedDict[MarketKey, LiveMarket] = OrderedDict()
_clients: dict[str, blizzard.Client] = {}
_lock = threading.Lock()


def market(key: MarketKey, names_from: Engine | None = None) -> LiveMarket:
    with _lock:
        m = _markets.get(key)
        if m is None:
            creds = blizzard.credentials()
            if creds is None:
                raise blizzard.BlizzardError("Blizzard API credentials are not configured")
            client = _clients.get(key.region) or blizzard.Client(key.region, *creds)
            _clients[key.region] = client
            m = _markets[key] = LiveMarket(key, client, names_from)
            while len(_markets) > MAX_MARKETS:
                _markets.popitem(last=False)
        _markets.move_to_end(key)
        return m


def last_scans() -> dict[MarketKey, int]:
    """Newest snapshot time of each market this server has loaded."""
    return {k: max(s.ts for s in m.sides.values()) for k, m in list(_markets.items())}
