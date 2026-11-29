"""Write AHOracle_Data.lua into installed copies of the addon.

WoW addons can't read files or reach the network at runtime; they only load
the .lua files listed in their .toc at login or /reload. So the watcher writes
the price tables into the addon's folder (the same approach as TSM's desktop
app and AppData.lua), and the game picks them up on the next /reload.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from sqlalchemy.orm import Session

from .db import default_db_url, make_engine
from .export import addon_data_lua, realm_export
from .realms import find_realm, slugify
from .schema import ensure_schema

DATA_FILE = "AHOracle_Data.lua"
ADDON_FOLDER = "AHOracle"


def client_dir_of(sv_file: Path) -> Path:
    """<client>/WTF/Account/<acct>/SavedVariables/<file> -> <client>"""
    p = Path(sv_file)
    return p.parents[4] if len(p.parents) > 4 and p.parents[2].name == "Account" else p.parent


def installed_addon_dir(client_dir: Path) -> Path | None:
    d = Path(client_dir) / "Interface" / "AddOns" / ADDON_FOLDER
    return d if (d / f"{ADDON_FOLDER}.toc").exists() else None


def realms_from_results(results: list[dict]) -> set[tuple[str, str]]:
    """{("US", "Doomhowl"), ...} from ingest/upload results ("US-Doomhowl")."""
    out = set()
    for r in results:
        region, sep, name = str(r.get("realm") or "").partition("-")
        if sep and len(region) <= 4 and region.isupper() and name:
            out.add((region, name))
    return out


def _local_exports(realms: set[tuple[str, str]], db_url: str | None) -> list[dict]:
    engine = make_engine(db_url or default_db_url())
    ensure_schema(engine)
    out = []
    with Session(engine) as s:
        for region, name in sorted(realms):
            realm = find_realm(s, region, name)
            if realm is not None:
                out.append(realm_export(s, realm))
    return out


def _remote_exports(realms: set[tuple[str, str]], api_url: str, timeout: int = 60) -> list[dict]:
    out = []
    for region, name in sorted(realms):
        url = f"{api_url.rstrip('/')}/v1/realms/{region}/{slugify(name)}/export"
        req = urllib.request.Request(url, headers={"User-Agent": "AHOracle-Watcher/0.3"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            if e.code == 404:
                continue  # nobody has uploaded this realm yet
            raise
        # JSON object keys are strings; restore integer item IDs.
        for f in data.get("factions", {}).values():
            f["items"] = {int(k): v for k, v in f.get("items", {}).items()}
        out.append(data)
    return out


def build_exports(realms: set[tuple[str, str]], cfg: dict) -> tuple[str, list[dict]]:
    from .config import target
    mode, url = target(cfg)
    if mode == "api":
        return url, _remote_exports(realms, url)
    return "local", _local_exports(realms, url)


def write_data_file(addon_dir: Path, exports: list[dict], source: str) -> Path:
    path = Path(addon_dir) / DATA_FILE
    tmp = path.with_suffix(".lua.tmp")
    tmp.write_text(addon_data_lua(exports, source), encoding="utf-8")
    os.replace(tmp, path)  # atomic: WoW never reads a half-written file
    return path


def update_installed_addons(realms_by_client: dict[Path, set[tuple[str, str]]], cfg: dict,
                            log=print) -> list[Path]:
    """Refresh AHOracle_Data.lua in every client where the addon is installed."""
    written = []
    for client, realms in realms_by_client.items():
        addon_dir = installed_addon_dir(client)
        if addon_dir is None or not realms:
            continue
        try:
            source, exports = build_exports(realms, cfg)
        except Exception as e:
            log(f"  Could not build price data for {client.name}: {e}")
            continue
        path = write_data_file(addon_dir, exports, source)
        n_items = sum(len(f["items"]) for e in exports for f in e["factions"].values())
        log(f"  Wrote {path} ({len(exports)} realm(s), {n_items:,} item prices) at "
            f"{time.strftime('%H:%M:%S')}; /reload in game to load it.")
        written.append(path)
    return written
