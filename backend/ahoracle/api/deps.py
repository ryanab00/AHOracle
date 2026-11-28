"""Shared FastAPI dependencies: DB session and realm resolution."""
from __future__ import annotations

from fastapi import Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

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


def get_realm(
    region: str | None = Query(None, description="US, EU, KR, TW, CN"),
    realm: str | None = Query(None, description="Realm slug, e.g. 'doomhowl'"),
    db: Session = Depends(get_db),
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
