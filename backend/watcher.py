#!/usr/bin/env python3
"""AHOracle Watcher: ingest or upload AH addon data whenever WoW writes it.

Finds every supported addon's SavedVariables (AHOracle, AuctionDB/AHDB, aux,
Auctionator) in every account of every Classic client, and processes a file
again whenever WoW rewrites it (on logout or /reload).

Usage:
    python watcher.py                       # discover everything, watch forever
    python watcher.py --once                # process everything once and exit
    python watcher.py --sv-file PATH        # only this file (repeatable)
    python watcher.py --api-url https://... --api-key aho_...   # upload mode (saved)
    python watcher.py --region EU           # region for addons that don't record it

Without an API URL + key, data goes into the local database (backend/ahoracle.db).
For a graphical version, use watcher_gui.py.
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ahoracle.addon_data import client_dir_of, realms_from_results, update_installed_addons  # noqa: E402
from ahoracle.config import find_addon_files, load as load_config, save as save_config  # noqa: E402
from ahoracle.sources import source_for  # noqa: E402
from ahoracle.uploader import UploadError, format_result, process_files  # noqa: E402


def _log(msg: str) -> None:
    print(f"{datetime.now():%H:%M:%S}  {msg}", flush=True)


def resolve_files(cfg: dict, explicit: list[Path] | None = None) -> list[Path]:
    if explicit:
        return [p for p in explicit if p.exists()]
    if cfg.get("sv_files"):
        return [Path(p) for p in cfg["sv_files"] if Path(p).exists()]
    return find_addon_files()


# Realms seen per WoW client folder, so its addon data covers all of them.
_realms_by_client: dict[Path, set[tuple[str, str]]] = {}


def run_once(files: list[Path], cfg: dict) -> None:
    touched: set[Path] = set()
    for f in files:
        src = source_for(f)
        _log(f"Reading {src.label if src else '?'}: {f}")
        try:
            mode, results = process_files([f], cfg)
        except UploadError as e:
            _log(f"  Upload failed: {e}")
            continue
        except Exception as e:  # one bad file shouldn't stop the others
            _log(f"  Error: {e.__class__.__name__}: {e}")
            continue
        if not results:
            _log("  (nothing to import)")
        for r in results:
            _log(f"  [{mode}] {format_result(r)}")
        client = client_dir_of(f)
        _realms_by_client.setdefault(client, set()).update(realms_from_results(results))
        touched.add(client)

    # Refresh the in-game price data for clients whose files changed.
    update_installed_addons({c: _realms_by_client.get(c, set()) for c in touched}, cfg,
                            log=lambda m: _log(m.strip()))


def watch(files: list[Path], cfg: dict) -> None:
    poll, stable = int(cfg["poll_seconds"]), int(cfg["stable_seconds"])
    target = cfg["api_url"] if cfg.get("api_url") and cfg.get("api_key") else "local database"
    _log(f"Watching {len(files)} file(s); sending to {target}. Ctrl+C to stop.")
    run_once(files, cfg)

    mtimes = {f: f.stat().st_mtime for f in files}
    pending: dict[Path, float] = {}
    try:
        while True:
            time.sleep(poll)
            for f in files:
                try:
                    m = f.stat().st_mtime
                except FileNotFoundError:
                    continue
                if m != mtimes[f]:
                    mtimes[f], pending[f] = m, time.time()
            # WoW writes files over a few seconds; wait until they settle.
            ready = [f for f, t in pending.items() if time.time() - t >= stable]
            if ready:
                for f in ready:
                    pending.pop(f)
                _log(f"{len(ready)} file(s) changed.")
                run_once(ready, cfg)
    except KeyboardInterrupt:
        _log("Stopped.")


def main() -> int:
    ap = argparse.ArgumentParser(description="AHOracle Watcher")
    ap.add_argument("--sv-file", type=Path, action="append", help="Only process this file (repeatable)")
    ap.add_argument("--db", help="SQLAlchemy URL for local mode")
    ap.add_argument("--api-url", help="AHOracle API base URL (enables upload mode)")
    ap.add_argument("--api-key", help="Contributor API key (aho_...)")
    ap.add_argument("--region", help="Region for addons that don't record it (default US)")
    ap.add_argument("--realm", help="Realm for files that don't record it (AHOracle < 1.4)")
    ap.add_argument("--once", action="store_true", help="Process once and exit")
    args = ap.parse_args()

    cfg = load_config()
    changed = False
    for key, val in (("db_url", args.db), ("api_url", args.api_url), ("api_key", args.api_key),
                     ("realm", args.realm), ("region", args.region)):
        if val:
            cfg[key], changed = val, True
    if not cfg.get("region"):
        cfg["region"], changed = "US", True
        _log("No region configured; assuming US (change with --region).")
    if changed:
        save_config(cfg)

    files = resolve_files(cfg, args.sv_file)
    if not files:
        _log("No supported AH addon data found. Pass --sv-file or run watcher_gui.py.")
        return 1

    if args.once:
        run_once(files, cfg)
    else:
        watch(files, cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
