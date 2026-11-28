"""POST /v1/ingest — authenticated scan upload for contributors.

Request:  JSON body `IngestRequest`, optionally gzip-compressed
          (Content-Encoding: gzip). Header `X-API-Key: aho_...`.
Response: one result per scan (accepted / skipped / rejected + reason).
"""
from __future__ import annotations

import gzip
import json
import time
import zlib
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..auth import contributor_for_key
from ..models import ScanLog
from ..pipeline import ingest_scan
from ..realms import normalize_region
from .deps import get_db

router = APIRouter(prefix="/v1", tags=["ingest"])

MAX_BODY_BYTES = 64 * 1024 * 1024      # after decompression
MAX_FUTURE_SECONDS = 5 * 60            # clock skew allowance
MAX_AGE_SECONDS = 7 * 86400            # don't accept stale scans
MAX_SCANS_PER_HOUR = 30                # per contributor


class ListingIn(BaseModel):
    item_id: int = Field(ge=1, le=10_000_000)
    item_name: str | None = Field(default=None, max_length=100)
    seller: str | None = Field(default=None, max_length=50)
    stack_size: int = Field(ge=1, le=1000)
    unit_buyout_price: int = Field(ge=1, le=100_000_000_000)
    time_left: int = Field(default=0, ge=0, le=4)


class RealmIn(BaseModel):
    region: str = Field(min_length=1, max_length=4)
    name: str = Field(min_length=1, max_length=64)


class ClientIn(BaseModel):
    interface: int | None = None
    season: int | None = None
    hardcore: bool = False
    addon_version: str | None = Field(default=None, max_length=20)


class ScanIn(BaseModel):
    realm: RealmIn
    client: ClientIn = ClientIn()
    faction: Literal["Alliance", "Horde", "Neutral"]
    zone: str | None = Field(default=None, max_length=80)
    scan_timestamp: int
    listings: list[ListingIn] = Field(max_length=200_000)


class IngestRequest(BaseModel):
    scans: list[ScanIn] = Field(min_length=1, max_length=6)


async def _read_body(request: Request) -> bytes:
    raw = await request.body()
    if request.headers.get("content-encoding", "").lower() == "gzip":
        try:
            d = zlib.decompressobj(wbits=16 + zlib.MAX_WBITS)
            raw = d.decompress(raw, MAX_BODY_BYTES + 1)
        except (zlib.error, gzip.BadGzipFile):
            raise HTTPException(400, "Body is not valid gzip")
    if len(raw) > MAX_BODY_BYTES:
        raise HTTPException(413, "Body too large")
    return raw


@router.post("/ingest")
async def ingest(
    request: Request,
    x_api_key: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    contributor = contributor_for_key(db, x_api_key)
    if contributor is None:
        raise HTTPException(401, "Missing or invalid X-API-Key")

    try:
        payload = IngestRequest.model_validate(json.loads(await _read_body(request)))
    except json.JSONDecodeError:
        raise HTTPException(400, "Body is not valid JSON")
    except ValidationError as e:
        raise HTTPException(422, e.errors(include_url=False, include_context=False)[:20])

    now = int(time.time())
    recent = db.scalar(
        select(func.count()).select_from(ScanLog)
        .where(ScanLog.contributor_id == contributor.contributor_id,
               ScanLog.ingested_at >= now - 3600)
    ) or 0
    if recent + len(payload.scans) > MAX_SCANS_PER_HOUR:
        raise HTTPException(429, f"Rate limit: {MAX_SCANS_PER_HOUR} scans per hour")

    results = []
    for scan in payload.scans:
        reason = None
        if normalize_region(scan.realm.region) == "??":
            reason = f"unknown region {scan.realm.region!r}"
        elif scan.scan_timestamp > now + MAX_FUTURE_SECONDS:
            reason = "scan_timestamp is in the future"
        elif scan.scan_timestamp < now - MAX_AGE_SECONDS:
            reason = "scan is older than 7 days"
        elif not scan.listings:
            reason = "scan has no listings"

        if reason:
            contributor.scans_rejected += 1
            results.append({"faction": scan.faction, "realm": scan.realm.name,
                            "status": "rejected", "reason": reason})
            continue

        r = ingest_scan(db, scan.model_dump(), contributor_id=contributor.contributor_id, now=now)
        skipped = r.pop("skipped")
        if skipped:
            results.append({**r, "status": "skipped", "reason": skipped})
        else:
            contributor.scans_accepted += 1
            contributor.listings_dropped += r["dropped"]
            results.append({**r, "status": "accepted"})
        db.commit()

    db.commit()
    return {"contributor": contributor.name, "results": results}
