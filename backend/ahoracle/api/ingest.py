"""POST /v1/ingest — authenticated scan upload for contributors.

Request:  JSON body `IngestRequest` (full `scans`, daily `prices` and/or
          captured `recipes`),
          optionally gzip-compressed
          (Content-Encoding: gzip). Header `X-API-Key: aho_...`.
          Keys come from signing in on the site (Discord / Battle.net) or
          `cli.py create-key`. Without one, the upload is anonymous and limited
          per IP, if the server allows that (see oauth.keyless_uploads_allowed).
Response: one result per scan (accepted / skipped / rejected + reason).

POST /v1/upload: the same, from a raw SavedVariables file (the website's upload page).
"""
from __future__ import annotations

import gzip
import json
import os
import tempfile
import threading
import time
import zlib
from collections import deque
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field, ValidationError, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import oauth
from ..auth import contributor_for_key
from ..models import Contributor, ImportLog, ScanLog
from ..pipeline import ingest_prices, ingest_recipes, ingest_scan
from ..realms import normalize_region
from ..sources import SOURCES, Context, read_file, source_for
from .deps import get_db

router = APIRouter(prefix="/v1", tags=["ingest"])

MAX_BODY_BYTES = 64 * 1024 * 1024      # after decompression
MAX_FUTURE_SECONDS = 5 * 60            # clock skew allowance
MAX_AGE_SECONDS = 7 * 86400            # don't accept stale scans
MAX_SCANS_PER_HOUR = 30                # per contributor
MAX_PRICE_BATCHES_PER_HOUR = 60        # per contributor
MAX_PRICE_AGE_SECONDS = 180 * 86400    # price history older than this is ignored


class ListingIn(BaseModel):
    item_id: int = Field(ge=1, le=10_000_000)
    item_name: str | None = Field(default=None, max_length=100)
    seller: str | None = Field(default=None, max_length=50)
    stack_size: int = Field(ge=1, le=1000)
    unit_buyout_price: int = Field(ge=1, le=100_000_000_000)
    time_left: int = Field(default=0, ge=0, le=4)


class ItemInfoIn(BaseModel):
    item_id: int = Field(ge=1, le=10_000_000)
    quality: str | None = Field(default=None, max_length=20)
    required_level: int | None = Field(default=None, ge=0, le=100)
    item_class: str | None = Field(default=None, max_length=40)
    item_subclass: str | None = Field(default=None, max_length=40)
    equip_slot: str | None = Field(default=None, max_length=32)


class RealmIn(BaseModel):
    region: str = Field(min_length=1, max_length=4)
    name: str = Field(min_length=1, max_length=64)
    # Realms sharing this realm's auction house (connected realms).
    connected: list[str] = Field(default=[], max_length=50)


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
    items: list[ItemInfoIn] = Field(default=[], max_length=100_000)


class PriceObservationIn(BaseModel):
    item_id: int = Field(ge=1, le=10_000_000)
    day: int = Field(description="Epoch seconds of 00:00 UTC on the observed day")
    min_buyout: int = Field(ge=1, le=100_000_000_000)
    quantity: int | None = Field(default=None, ge=0, le=10_000_000)


class PricesIn(BaseModel):
    """Daily minimum prices from an addon that doesn't keep full scans."""
    source: str = Field(pattern=r"^[a-z0-9][a-z0-9\-]{0,23}$")
    realm: RealmIn
    faction: Literal["Alliance", "Horde", "Neutral"]
    observations: list[PriceObservationIn] = Field(min_length=1, max_length=200_000)


class RecipeIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    profession: str = Field(min_length=1, max_length=40)
    spell_id: int | None = Field(default=None, ge=1, le=10_000_000)
    output_item_id: int | None = Field(default=None, ge=1, le=10_000_000)
    made_min: int = Field(default=1, ge=1, le=1000)
    made_max: int = Field(default=1, ge=1, le=1000)
    reagents: dict[int, int] = Field(min_length=1, max_length=20)
    seen_at: int = 0

    @model_validator(mode="after")
    def _reagents_valid(self):
        if any(not (0 < k <= 10_000_000 and 0 < v <= 1000) for k, v in self.reagents.items()):
            raise ValueError("reagent item ids and counts out of range")
        return self


class RecipesIn(BaseModel):
    """Recipes read from players' profession windows, for one game client version."""
    client: ClientIn = ClientIn()
    recipes: list[RecipeIn] = Field(min_length=1, max_length=5000)


class IngestRequest(BaseModel):
    scans: list[ScanIn] = Field(default=[], max_length=6)
    prices: list[PricesIn] = Field(default=[], max_length=10)
    recipes: list[RecipesIn] = Field(default=[], max_length=4)

    @model_validator(mode="after")
    def _not_empty(self):
        if not self.scans and not self.prices and not self.recipes:
            raise ValueError("send at least one of `scans`, `prices` or `recipes`")
        return self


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


# ─── Contributors and limits ─────────────────────────────────────────────
# A valid X-API-Key identifies a contributor (per-contributor hourly limits).
# Without a key the upload counts as "anonymous", limited per IP address, but
# only while keyless uploads are allowed (by default, until a sign-in service
# is configured).
# Bad data is handled the same either way (outlier filtering in the pipeline).

ANONYMOUS = "anonymous"
KEYLESS_UPLOADS_PER_IP_PER_HOUR = int(os.getenv("AHORACLE_UPLOADS_PER_IP_PER_HOUR", "12"))


class _IpLimiter:
    """Sliding one-hour window per IP. In memory, so per server instance: a
    speed bump against floods, not an exact quota."""

    def __init__(self):
        self._lock = threading.Lock()
        self._by_ip: dict[str, deque] = {}

    def check(self, ip: str, limit: int, now: float | None = None) -> bool:
        now = now or time.time()
        with self._lock:
            q = self._by_ip.setdefault(ip, deque())
            while q and q[0] <= now - 3600:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True


upload_limiter = _IpLimiter()


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() or (request.client.host if request.client else "?")


def anonymous_contributor(db: Session) -> Contributor:
    c = db.scalar(select(Contributor).where(Contributor.name == ANONYMOUS))
    if c is None:
        # Not a SHA-256 hex digest, so no API key can ever match it.
        c = Contributor(name=ANONYMOUS, api_key_hash="!anonymous", created_at=int(time.time()),
                        is_active=True, scans_accepted=0, scans_rejected=0, listings_dropped=0)
        db.add(c)
        db.flush()
    return c


def resolve_contributor(db: Session, request: Request, api_key: str | None) -> tuple[Contributor, bool]:
    """(contributor, keyed). A key that is present but wrong is an error."""
    if api_key:
        c = contributor_for_key(db, api_key)
        if c is None:
            raise HTTPException(401, "Invalid or revoked upload key. Sign in again on the Upload page "
                                     f"({oauth.site_url()}/upload) to get a new one.")
        return c, True
    if not oauth.keyless_uploads_allowed():
        raise HTTPException(401, f"Uploads need an account: sign in on {oauth.site_url()}/upload "
                                 "(Discord or Battle.net). For the watcher, create an upload key there.")
    if not upload_limiter.check(client_ip(request), KEYLESS_UPLOADS_PER_IP_PER_HOUR):
        raise HTTPException(429, f"Limit of {KEYLESS_UPLOADS_PER_IP_PER_HOUR} uploads per hour "
                                 "without an API key; try again later.")
    return anonymous_contributor(db), False


def _check_contributor_limits(db: Session, contributor: Contributor, n_scans: int, n_prices: int, now: int):
    recent = db.scalar(
        select(func.count()).select_from(ScanLog)
        .where(ScanLog.contributor_id == contributor.contributor_id,
               ScanLog.ingested_at >= now - 3600)
    ) or 0
    if recent + n_scans > MAX_SCANS_PER_HOUR:
        raise HTTPException(429, f"Rate limit: {MAX_SCANS_PER_HOUR} scans per hour")
    recent_imports = db.scalar(
        select(func.count()).select_from(ImportLog)
        .where(ImportLog.contributor_id == contributor.contributor_id,
               ImportLog.imported_at >= now - 3600)
    ) or 0
    if recent_imports + n_prices > MAX_PRICE_BATCHES_PER_HOUR:
        raise HTTPException(429, f"Rate limit: {MAX_PRICE_BATCHES_PER_HOUR} price batches per hour")


# ─── Processing (shared by /ingest and /upload) ──────────────────────────

def process(db: Session, contributor: Contributor, scans: list[ScanIn], prices: list[PricesIn],
            recipes: list[RecipesIn], now: int) -> list[dict]:
    results = []
    for batch in recipes:
        r = ingest_recipes(db, batch.model_dump(), now=now)
        results.append({**r, "kind": "recipes", "status": "accepted"})
        db.commit()

    for batch in prices:
        if normalize_region(batch.realm.region) == "??":
            results.append({"faction": batch.faction, "realm": batch.realm.name, "source": batch.source,
                            "status": "rejected", "reason": f"unknown region {batch.realm.region!r}"})
            continue
        rec = batch.model_dump()
        # Day-align, and ignore anything outside the accepted window.
        rec["observations"] = [
            {**o, "day": o["day"] // 86400 * 86400} for o in rec["observations"]
            if now - MAX_PRICE_AGE_SECONDS <= o["day"] <= now + MAX_FUTURE_SECONDS
        ]
        if not rec["observations"]:
            results.append({"faction": batch.faction, "realm": batch.realm.name, "source": batch.source,
                            "status": "rejected", "reason": "no observations within the last 180 days"})
            continue
        r = ingest_prices(db, rec, contributor_id=contributor.contributor_id, now=now)
        contributor.listings_dropped += r["dropped"]
        results.append({**r, "status": "accepted"})
        db.commit()

    for scan in sorted(scans, key=lambda s: s.scan_timestamp):  # oldest first: each diffs against the last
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
    return results


@router.post("/ingest")
async def ingest(
    request: Request,
    x_api_key: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    """Structured upload (what the watcher sends). The API key is optional."""
    contributor, keyed = resolve_contributor(db, request, x_api_key)
    try:
        payload = IngestRequest.model_validate(json.loads(await _read_body(request)))
    except json.JSONDecodeError:
        raise HTTPException(400, "Body is not valid JSON")
    except ValidationError as e:
        raise HTTPException(422, e.errors(include_url=False, include_context=False)[:20])

    now = int(time.time())
    if keyed:
        _check_contributor_limits(db, contributor, len(payload.scans), len(payload.prices), now)
    results = process(db, contributor, payload.scans, payload.prices, payload.recipes, now)
    return {"contributor": contributor.name, "results": results}


# ─── File upload (the website's drag-and-drop page) ──────────────────────

MAX_UPLOAD_RECORDS = 200  # scans + price batches + recipe batches in one file


def _label(rec: dict) -> dict:
    if rec["kind"] == "recipes":
        return {"kind": "recipes"}
    out = {"kind": rec["kind"], "realm": rec["realm"]["name"], "faction": rec.get("faction")}
    if rec.get("source"):
        out["source"] = rec["source"]
    return out


@router.post("/upload")
async def upload_file(
    request: Request,
    filename: str = Query(..., max_length=80, description="SavedVariables file name, e.g. AHOracle.lua"),
    region: str = Query("", max_length=4, description="US, EU, KR, TW, CN (most addons don't record it)"),
    realm: str = Query("", max_length=64, description="Realm, for addons that don't record it"),
    x_api_key: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    """Upload a raw SavedVariables file as the request body (optionally gzip,
    with Content-Encoding: gzip). Any supported addon's file works."""
    name = Path(filename).name
    if source_for(name) is None:
        supported = sorted({f for s in SOURCES for f in s.files})
        raise HTTPException(400, f"No parser for {name!r}. Supported files: {', '.join(supported)}")
    contributor, keyed = resolve_contributor(db, request, x_api_key)
    raw = await _read_body(request)
    if not raw.strip():
        raise HTTPException(400, "The file is empty")

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / name
        path.write_bytes(raw)
        try:
            records = read_file(path, Context(region=region or None, realm=realm or None))
        except Exception as e:  # a malformed file is the user's problem to know about, not a 500
            raise HTTPException(400, f"Couldn't read {name}: {type(e).__name__}: {str(e)[:200]}")
    if not records:
        return {"contributor": contributor.name, "file": name, "results": [],
                "note": "No auction data in this file. Scan at an AH in game, then /reload or log out first."}
    if len(records) > MAX_UPLOAD_RECORDS:
        raise HTTPException(413, f"File has {len(records)} data sets; the limit is {MAX_UPLOAD_RECORDS}")

    scans, prices, recipes, results = [], [], [], []
    models = {"scan": (ScanIn, scans), "prices": (PricesIn, prices), "recipes": (RecipesIn, recipes)}
    for rec in records:
        model, bucket = models[rec["kind"]]
        try:
            bucket.append(model.model_validate(
                {k: v for k, v in rec.items() if not k.startswith("_") and k != "kind"}))
        except ValidationError as e:
            err = e.errors(include_url=False, include_context=False)[0]
            where = ".".join(map(str, err["loc"]))
            results.append({**_label(rec), "status": "rejected", "reason": f"invalid data at {where}: {err['msg']}"})

    now = int(time.time())
    if keyed:
        _check_contributor_limits(db, contributor, len(scans), len(prices), now)
    results += process(db, contributor, scans, prices, recipes, now)
    return {"contributor": contributor.name, "file": name, "results": results}
