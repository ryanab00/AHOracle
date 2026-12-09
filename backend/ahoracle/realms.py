"""Realm identity: region / name / flavor resolution."""
from __future__ import annotations

import re
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import DimRealm

# GetCurrentRegion() ids → short codes.
REGION_BY_ID = {1: "US", 2: "KR", 3: "EU", 4: "TW", 5: "CN"}
REGIONS = set(REGION_BY_ID.values())

# C_Seasons.GetActiveSeason() values seen on 1.15.x clients. The exact
# numbering is Blizzard's and not formally documented; raw values are kept in
# scan_log.client_season so a wrong mapping can be fixed after the fact.
SEASON_FLAVOR = {
    2: "sod",           # Season of Discovery
    3: "hardcore",      # Hardcore
    11: "anniversary",  # Fresh / Anniversary
    12: "anniversary",  # Fresh Hardcore (Anniversary)
}

FLAVORS = {"era", "hardcore", "sod", "anniversary", "forever", "tbc", "unknown"}

# WoW Forever is patch 1.60.x. Interface numbers follow the patch number
# (1.15.9 -> 11509; Forever 1.60.1 -> 16001), so Forever reports 160xx.
FOREVER_INTERFACE = range(16000, 20000)


def slugify(name: str) -> str:
    """'Doomhowl' -> 'doomhowl', "Mirage Raceway" -> 'mirage-raceway'."""
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s or "unknown"


def normalize_region(region) -> str:
    """Accepts 'us', 'US', 1, '1' → 'US'. Unknown → 'US' is NOT assumed."""
    if isinstance(region, int) or (isinstance(region, str) and region.isdigit()):
        return REGION_BY_ID.get(int(region), "??")
    r = str(region or "").strip().upper()
    return r if r in REGIONS else "??"


def derive_flavor(interface: int | None, season: int | None, hardcore: bool | None) -> str:
    """Best-effort game flavor from what the client reports."""
    iface = int(interface or 0)
    if 20000 <= iface < 30000:
        return "tbc"
    if iface in FOREVER_INTERFACE:
        return "forever"
    if season and int(season) in SEASON_FLAVOR:
        return SEASON_FLAVOR[int(season)]
    if hardcore:
        return "hardcore"
    if 10000 <= iface < 20000:
        return "era"
    return "unknown"


def market_realm(session: Session, realm: DimRealm) -> DimRealm:
    """The realm whose rows hold this realm's auction house data."""
    if realm.market_realm_id and realm.market_realm_id != realm.realm_id:
        return session.get(DimRealm, realm.market_realm_id) or realm
    return realm


# Named clusters. The game reports a realm's connected realms with each scan
# (GetAutoCompleteRealms); a cluster listed here gets a market row of its own,
# named after the cluster, instead of borrowing one member realm's name. The
# member list is the game's own (from a Thunderfury scan, Dec 2026) and is only
# a fallback for scans that report none.
KNOWN_CLUSTERS: dict[tuple[str, str], dict[str, list[str]]] = {
    ("US", "era"): {
        "Whitemane Cluster": ["Whitemane", "Anathema", "Arcanite Reaper", "Bigglesworth", "Blaumeux",
                              "Fairbanks", "Kurinnaxx", "Rattlegore", "Smolderweb", "Thunderfury"],
    },
}


def realm_key(name: str) -> str:
    """Spelling-insensitive key: the client reports 'ArcaniteReaper' and "Sul'thraze"
    as 'Sulthraze' in connected lists, but 'Arcanite Reaper' as the realm name."""
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def known_cluster(region: str, flavor: str, names) -> tuple[str, list[str]] | None:
    """(market name, members) of the named cluster any of `names` belongs to."""
    keys = {realm_key(n) for n in names}
    for market, members in KNOWN_CLUSTERS.get((normalize_region(region), flavor), {}).items():
        if keys & {realm_key(m) for m in members}:
            return market, members
    return None


def link_connected(session: Session, realm: DimRealm, connected: list[str] | None) -> DimRealm:
    """Join `realm` and the realms connected to it into one market; return the market realm.

    The market realm is one that already is a cluster's market, else the
    oldest realm in the group (the one most likely to have history). Connected
    realms not seen before are created so a later scan from them lands in the
    same market.
    """
    names = {str(n).strip() for n in (connected or []) if str(n).strip()}
    known = known_cluster(realm.region, realm.flavor, names | {realm.name})
    if known:
        names |= set(known[1])
    names = {n for n in names if realm_key(n) != realm_key(realm.name)}
    if known:
        hub = get_or_create_realm(session, realm.region, known[0], realm.flavor, resolve=False)
        for r in [realm] + [get_or_create_realm(session, realm.region, n, realm.flavor, resolve=False)
                            for n in sorted(names)]:
            r.market_realm_id = hub.realm_id
        session.flush()
        return hub
    if not names:
        return market_realm(session, realm)
    group = [realm] + [get_or_create_realm(session, realm.region, n, realm.flavor, resolve=False)
                       for n in sorted(names)]
    markets = [market_realm(session, r) for r in group]
    existing = [m for m, r in zip(markets, group) if m.realm_id != r.realm_id]
    market = min(existing or group, key=lambda r: r.realm_id)
    for r in group:
        r.market_realm_id = None if r.realm_id == market.realm_id else market.realm_id
    session.flush()
    return market


def cluster_names(session: Session, market: DimRealm) -> list[str]:
    """Names of the realms that share `market`'s auction house (including itself)."""
    rows = session.scalars(select(DimRealm.name).where(DimRealm.market_realm_id == market.realm_id))
    return sorted({market.name, *rows})


def get_or_create_realm(session: Session, region: str, name: str, flavor: str,
                        resolve: bool = True) -> DimRealm:
    """The realm row for region+name. With `resolve`, a connected realm returns
    its cluster's market realm, which is where its data belongs."""
    region = normalize_region(region)
    slug = slugify(name)
    realm = session.scalar(
        select(DimRealm).where(DimRealm.region == region, DimRealm.slug == slug)
    )
    if realm is None:   # same realm spelled without spaces/apostrophes ("ArcaniteReaper")
        key = realm_key(name)
        realm = next((r for r in session.scalars(select(DimRealm).where(DimRealm.region == region))
                      if realm_key(r.name) == key), None)
        if realm is not None and len(name) > len(realm.name):   # keep the spaced spelling
            realm.name, realm.slug = name, slug
    if realm is None:
        realm = DimRealm(region=region, name=name, slug=slug,
                         flavor=flavor, first_seen=int(time.time()))
        session.add(realm)
        session.flush()  # assign realm_id
    elif realm.flavor == "unknown" and flavor != "unknown":
        realm.flavor = flavor
    return market_realm(session, realm) if resolve else realm


def find_realm(session: Session, region: str | None, slug: str | None) -> DimRealm | None:
    """Look up by region+slug; slug alone works when it's unambiguous."""
    if not slug:
        return None
    stmt = select(DimRealm).where(DimRealm.slug == slugify(slug))
    if region:
        stmt = stmt.where(DimRealm.region == normalize_region(region))
    rows = list(session.scalars(stmt))
    return market_realm(session, rows[0]) if len(rows) == 1 else None
