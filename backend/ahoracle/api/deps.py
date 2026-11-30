"""Shared FastAPI dependencies: DB session and realm resolution.

Read routes use `get_market_db`: for a WoW Forever market (?realm=forever-pvp)
that is the live in-memory market (see ahoracle/live.py), otherwise the
stored database.
"""
from __future__ import annotations

from fastapi import Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import blizzard, live
from ..db import make_engine
from ..models import DimRealm, ScanLog
from ..schema import ensure_schema
from ..realms import find_realm

engine = make_engine()


def init_db() -> None:
    ensure_schema(engine)


def get_db():
    with Session(engine) as session:
        yield session


def get_market_db(request: Request):
    """The stored DB, or for a Forever market its live snapshot. Requests that
    name a faction load only that one; the rest load all three houses."""
    q = request.query_params
    key = live.find(q.get("region"), q.get("realm"))
    if key is None:
        yield from get_db()
        return
    try:
        m = live.market(key, names_from=engine)
        faction = q.get("faction")
        m.ensure([faction] if faction in live.FACTIONS else live.FACTIONS)
    except (blizzard.BlizzardError, OSError) as e:
        raise HTTPException(503, f"Blizzard's auction data for {key.region} {key.name} "
                                 f"is unavailable right now ({e}). Try again shortly.")
    request.state.live = True
    with Session(m.engine) as session:
        yield session


def get_realm(
    region: str | None = Query(None, description="US, EU, KR, TW, CN"),
    realm: str | None = Query(None, description="Realm slug, e.g. 'doomhowl' or 'forever-pvp'"),
    db: Session = Depends(get_market_db),
) -> DimRealm:
    """Resolve ?region=&realm=. With neither, use the most recently scanned realm."""
    if realm:
        r = find_realm(db, region, realm)
        if r is None:
            raise HTTPException(404, f"Unknown or ambiguous realm {realm!r}; see /realms")
        return r
    latest = db.scalar(select(ScanLog.realm_id).order_by(ScanLog.scan_timestamp.desc()).limit(1))
    r = db.get(DimRealm, latest) if latest is not None else None
    if r is None:
        raise HTTPException(404, "No scans ingested yet")
    return r
