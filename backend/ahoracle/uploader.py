"""Turn AH addons' SavedVariables into ingested data, locally or via the API.

Two modes, chosen by what's configured:
  upload  api_url + api_key set  -> POST gzip JSON to {api_url}/v1/ingest
  local   otherwise              -> write straight into the database at db_url

Both return the same list of per-record result dicts.
"""
from __future__ import annotations

import gzip
import json
import urllib.error
import urllib.request
from pathlib import Path

from sqlalchemy.orm import Session

from . import pipeline
from .db import default_db_url, make_engine
from .config import target
from .realms import normalize_region
from .schema import ensure_schema
from .sources import Context, read_file

SCANS_PER_REQUEST = 6       # matches the server's IngestRequest limits
PRICE_BATCHES_PER_REQUEST = 10
USER_AGENT = "AHOracle-Watcher/0.3"


class UploadError(RuntimeError):
    pass


def context_from(cfg: dict) -> Context:
    return Context(region=cfg.get("region") or None, realm=cfg.get("realm") or None)


def load_records(paths: list[Path], ctx: Context) -> list[dict]:
    records = []
    for p in paths:
        for rec in read_file(p, ctx):
            rec["_file"] = p.name
            records.append(rec)
    return records


def _reject_unknown_region(rec: dict) -> dict | None:
    if "realm" not in rec:
        return None  # recipes are per game version, not per realm
    if normalize_region(rec["realm"]["region"]) == "??":
        return {"realm": rec["realm"]["name"], "faction": rec["faction"], "status": "rejected",
                "reason": "unknown region (set --region, e.g. US)", "file": rec.get("_file")}
    return None


def ingest_local(records: list[dict], db_url: str | None = None) -> list[dict]:
    engine = make_engine(db_url or default_db_url())
    ensure_schema(engine)
    results = []
    # Price points first so a same-day scan in this batch takes precedence;
    # scans oldest first so each one diffs against the one before it.
    recipes = [r for r in records if r["kind"] == "recipes"]
    prices = [r for r in records if r["kind"] == "prices"]
    scans = sorted((r for r in records if r["kind"] == "scan"), key=lambda s: s["scan_timestamp"])
    for rec in recipes + prices + scans:
        bad = _reject_unknown_region(rec)
        if bad:
            results.append(bad)
            continue
        with Session(engine) as session:
            if rec["kind"] == "recipes":
                r = pipeline.ingest_recipes(session, rec)
                r["status"] = "accepted"
            elif rec["kind"] == "prices":
                r = pipeline.ingest_prices(session, rec)
                r["status"] = "accepted"
            else:
                r = pipeline.ingest_scan(session, rec)
                skipped = r.pop("skipped")
                r["status"], r["reason"] = ("skipped", skipped) if skipped else ("accepted", None)
            session.commit()
        results.append({**r, "kind": rec["kind"], "file": rec.get("_file")})
    return results


def _wire(rec: dict) -> dict:
    return {k: v for k, v in rec.items() if not k.startswith("_") and k != "kind"}


def _post(url: str, api_key: str | None, body: dict, timeout: int) -> list[dict]:
    req = urllib.request.Request(url, data=gzip.compress(json.dumps(body).encode("utf-8")),
                                 method="POST", headers={
                                     "Content-Type": "application/json",
                                     "Content-Encoding": "gzip",
                                     **({"X-API-Key": api_key} if api_key else {}),
                                     "User-Agent": USER_AGENT,
                                 })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())["results"]
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:500]
        raise UploadError(f"HTTP {e.code} from {url}: {detail}") from None
    except urllib.error.URLError as e:
        raise UploadError(f"Could not reach {url}: {e.reason}") from None


def upload(records: list[dict], api_url: str, api_key: str | None = None, timeout: int = 120) -> list[dict]:
    url = api_url.rstrip("/") + "/v1/ingest"
    results = []
    recipes = [r for r in records if r["kind"] == "recipes"]
    prices = [r for r in records if r["kind"] == "prices"]
    scans = sorted((r for r in records if r["kind"] == "scan"), key=lambda s: s["scan_timestamp"])
    for i in range(0, len(recipes), 4):
        results += _post(url, api_key, {"recipes": [_wire(r) for r in recipes[i:i + 4]]}, timeout)
    for i in range(0, len(prices), PRICE_BATCHES_PER_REQUEST):
        results += _post(url, api_key, {"prices": [_wire(r) for r in prices[i:i + PRICE_BATCHES_PER_REQUEST]]}, timeout)
    for i in range(0, len(scans), SCANS_PER_REQUEST):
        results += _post(url, api_key, {"scans": [_wire(r) for r in scans[i:i + SCANS_PER_REQUEST]]}, timeout)
    return results


def process_files(paths: list[Path], cfg: dict) -> tuple[str, list[dict]]:
    """Ingest or upload every record in the given SavedVariables files.

    cfg keys: db_url, api_url, api_key, region (most addons don't record it),
    realm (for files from addons that don't record the realm at all).
    """
    records = load_records(paths, context_from(cfg))
    mode, url = target(cfg)
    if mode == "api":
        return "upload", upload(records, url, cfg.get("api_key"))
    return "local", ingest_local(records, url)


def process_file(path: Path, cfg: dict) -> tuple[str, list[dict]]:
    return process_files([Path(path)], cfg)


def _day(ts) -> str:
    import time
    return time.strftime("%Y-%m-%d", time.gmtime(ts)) if ts else "?"


def format_result(r: dict) -> str:
    if r.get("kind") == "recipes":
        return f"{'recipes (' + str(r.get('flavor')) + ')':<30} {r.get('recipes', 0):>6} recipes, {r.get('new', 0)} new"
    where = f"{r.get('realm', '?'):<20} {r.get('faction', '?'):<9}"
    if r.get("status") != "accepted":
        return f"{where} {r.get('status')}: {r.get('reason')}"
    if "observations" in r:
        return (f"{where} {r['source']:<17} {r['written']:>6} daily prices "
                f"({_day(r['first_day'])}..{_day(r['last_day'])}), "
                f"{r['kept_scan_days']} days already had scans, {r['dropped']} dropped")
    return (f"{where} {'scan':<17} {r['listings']:>6} listings  {r['sold']:>4} sold  "
            f"{r['relisted']:>4} relisted  {r['unknown']:>5} unknown  {r['dropped']:>3} dropped")
