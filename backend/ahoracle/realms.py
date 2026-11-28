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

FLAVORS = {"era", "hardcore", "sod", "anniversary", "tbc", "unknown"}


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
    if season and int(season) in SEASON_FLAVOR:
        return SEASON_FLAVOR[int(season)]
    if hardcore:
        return "hardcore"
    if 10000 <= iface < 20000:
        return "era"
    return "unknown"


def get_or_create_realm(session: Session, region: str, name: str, flavor: str) -> DimRealm:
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
    return realm


def find_realm(session: Session, region: str | None, slug: str | None) -> DimRealm | None:
    """Look up by region+slug; slug alone works when it's unambiguous."""
    if not slug:
        return None
    stmt = select(DimRealm).where(DimRealm.slug == slugify(slug))
    if region:
        stmt = stmt.where(DimRealm.region == normalize_region(region))
    rows = list(session.scalars(stmt))
    return rows[0] if len(rows) == 1 else None
