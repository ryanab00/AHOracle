"""Turn a SavedVariables file into ingested scans, locally or via the API.

Two modes, chosen by what's configured:
  upload  api_url + api_key set  -> POST gzip JSON to {api_url}/v1/ingest
  local   otherwise              -> write straight into the database at db_url

Both return the same list of per-scan result dicts.
"""
from __future__ import annotations

import gzip
import json
import urllib.error
import urllib.request
from pathlib import Path

from sqlalchemy.orm import Session

from . import parse, pipeline
from .db import default_db_url, make_engine
from .models import Base
from .realms import normalize_region

SCANS_PER_REQUEST = 6  # matches the server's IngestRequest limit
USER_AGENT = "AHOracle-Watcher/0.2"


class UploadError(RuntimeError):
    pass


def load_scans(sv_path: Path, default_realm: dict | None = None) -> list[dict]:
    db = parse.parse_saved_variables(sv_path)
    return [scan for _, scan in parse.extract_scans(db, default_realm=default_realm)]


def ingest_local(scans: list[dict], db_url: str | None = None) -> list[dict]:
    engine = make_engine(db_url or default_db_url())
    Base.metadata.create_all(engine)
    results = []
    # Oldest first, so each scan diffs against the one before it.
    for scan in sorted(scans, key=lambda s: s["scan_timestamp"]):
        if normalize_region(scan["realm"]["region"]) == "??":
            results.append({"realm": scan["realm"]["name"], "faction": scan["faction"],
                            "status": "rejected",
                            "reason": "unknown region (set --region, e.g. US)"})
            continue
        with Session(engine) as session:
            r = pipeline.ingest_scan(session, scan)
            session.commit()
        results.append({**r, "status": "skipped" if r.get("skipped") else "accepted",
                        "reason": r.get("skipped") or None})
    return results


def upload(scans: list[dict], api_url: str, api_key: str, timeout: int = 120) -> list[dict]:
    url = api_url.rstrip("/") + "/v1/ingest"
    results = []
    ordered = sorted(scans, key=lambda s: s["scan_timestamp"])
    for i in range(0, len(ordered), SCANS_PER_REQUEST):
        body = gzip.compress(json.dumps({"scans": ordered[i:i + SCANS_PER_REQUEST]}).encode("utf-8"))
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "Content-Type": "application/json",
            "Content-Encoding": "gzip",
            "X-API-Key": api_key,
            "User-Agent": USER_AGENT,
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                results.extend(json.loads(resp.read())["results"])
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500]
            raise UploadError(f"HTTP {e.code} from {url}: {detail}") from None
        except urllib.error.URLError as e:
            raise UploadError(f"Could not reach {url}: {e.reason}") from None
    return results


def process_file(sv_path: Path, cfg: dict) -> tuple[str, list[dict]]:
    """Ingest or upload every scan in the file according to `cfg`.

    cfg keys: db_url, api_url, api_key, region, realm (default realm for
    files from addon versions before 1.4).
    """
    default_realm = {"region": cfg.get("region") or ("US" if cfg.get("realm") else None),
                     "name": cfg.get("realm")}
    scans = load_scans(sv_path, default_realm)
    if cfg.get("api_url") and cfg.get("api_key"):
        return "upload", upload(scans, cfg["api_url"], cfg["api_key"])
    return "local", ingest_local(scans, cfg.get("db_url"))


def format_result(r: dict) -> str:
    where = f"{r.get('realm', '?'):<22} {r.get('faction', '?'):<9}"
    if r.get("status") == "accepted":
        return (f"{where} {r['listings']:>6} listings  {r['sold']:>4} sold  "
                f"{r['relisted']:>4} relisted  {r['unknown']:>5} unknown  {r['dropped']:>3} dropped")
    return f"{where} {r.get('status')}: {r.get('reason')}"
