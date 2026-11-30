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


# Forever has no realms. Each region (continent) runs one megaserver per
# ruleset (Normal, PvP, RP, RP-PvP), and each has its own auction houses. A
# Forever market is filed as the realm "Forever <ruleset>", e.g. US-Forever PvP.
FOREVER_MARKET = "Forever"
RULESETS = ("Normal", "PvP", "RP", "RP-PvP")


def canonical_ruleset(text: str | None) -> str | None:
    """'Roleplay PvP' / 'RPPvP' -> 'RP-PvP', 'PvE' -> 'Normal'; None if unknown."""
    words = set(re.findall(r"[a-z]+", str(text or "").lower()))
    compact = re.sub(r"[^a-z]", "", str(text or "").lower())
    rp = bool(words & {"rp", "roleplay", "roleplaying"}) or compact in ("rppvp", "roleplaypvp")
    pvp = "pvp" in words or compact.endswith("pvp")
    if rp and pvp:
        return "RP-PvP"
    if rp:
        return "RP"
    if pvp:
        return "PvP"
    if words & {"normal", "pve", "standard"}:
        return "Normal"
    return None


def _shard_ruleset(shard: str) -> str | None:
    """'CAMWOWEU4Realm6PvP' -> 'PvP', '...Realm2RPPvP' -> 'RP-PvP'."""
    m = re.search(r"(roleplaypvp|rppvp|roleplay|rp|pvp|pve|normal)$", str(shard).lower())
    return canonical_ruleset({"rppvp": "rp pvp", "roleplaypvp": "rp pvp"}.get(m.group(1), m.group(1))) if m else None


def forever_market_name(name: str) -> str:
    """A Forever client reports its shard (e.g. 'CAMWOWEU4Realm6PvP') as the
    realm. Every shard of a ruleset shares that megaserver's AH, so file it
    under 'Forever <ruleset>' ('Forever' alone if the ruleset can't be read)."""
    if str(name).lower().startswith("forever"):
        return name
    ruleset = _shard_ruleset(name)
    return f"{FOREVER_MARKET} {ruleset}" if ruleset else FOREVER_MARKET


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


def link_connected(session: Session, realm: DimRealm, connected: list[str] | None) -> DimRealm:
    """Join `realm` and the realms connected to it into one market; return the market realm.

    The market realm is one that already is a cluster's market, else the
    oldest realm in the group (the one most likely to have history). Connected
    realms not seen before are created so a later scan from them lands in the
    same market.
    """
    names = {str(n).strip() for n in (connected or []) if str(n).strip()} - {realm.name}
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
