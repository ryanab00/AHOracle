#!/usr/bin/env python3
"""AHOracle Watcher: ingest or upload SavedVariables whenever WoW writes them.

WoW writes SavedVariables on logout or /reload, so a scan shows up a few
seconds after either.

Usage:
    python watcher.py                       # auto-detect WoW, watch forever
    python watcher.py --once                # process once and exit
    python watcher.py --sv-file PATH
    python watcher.py --api-url https://... --api-key aho_...   # upload mode (saved)
    python watcher.py --realm Doomhowl --region US              # for pre-1.4 addon files

Without an API URL + key, scans go into the local database (backend/ahoracle.db).
For a graphical version, use watcher_gui.py.
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ahoracle.config import find_sv_file, load as load_config, save as save_config  # noqa: E402
from ahoracle.uploader import UploadError, format_result, process_file  # noqa: E402


def _log(msg: str) -> None:
    print(f"{datetime.now():%H:%M:%S}  {msg}", flush=True)


def run_once(sv_path: Path, cfg: dict) -> None:
    _log(f"Reading {sv_path.name}")
    try:
        mode, results = process_file(sv_path, cfg)
    except UploadError as e:
        _log(f"Upload failed: {e}")
        return
    except Exception as e:  # parse/DB errors: report and keep watching
        _log(f"Error: {e.__class__.__name__}: {e}")
        return
    if not results:
        _log("No scans in file.")
    for r in results:
        _log(f"  [{mode}] {format_result(r)}")


def watch(sv_path: Path, cfg: dict) -> None:
    poll, stable = int(cfg["poll_seconds"]), int(cfg["stable_seconds"])
    target = cfg["api_url"] if cfg.get("api_url") and cfg.get("api_key") else "local database"
    _log(f"Watching {sv_path}")
    _log(f"Sending to {target}. Ctrl+C to stop.")
    run_once(sv_path, cfg)

    last_mtime, pending_since = sv_path.stat().st_mtime, None
    try:
        while True:
            time.sleep(poll)
            try:
                mtime = sv_path.stat().st_mtime
            except FileNotFoundError:
                continue
            if mtime != last_mtime:
                last_mtime, pending_since = mtime, time.time()
            elif pending_since and time.time() - pending_since >= stable:
                _log("File changed, processing.")
                run_once(sv_path, cfg)
                pending_since = None
    except KeyboardInterrupt:
        _log("Stopped.")


def main() -> int:
    ap = argparse.ArgumentParser(description="AHOracle Watcher")
    ap.add_argument("--sv-file", type=Path, help="Path to AHOracle.lua")
    ap.add_argument("--db", help="SQLAlchemy URL for local mode")
    ap.add_argument("--api-url", help="AHOracle API base URL (enables upload mode)")
    ap.add_argument("--api-key", help="Contributor API key (aho_...)")
    ap.add_argument("--realm", help="Realm for files written by addon < 1.4")
    ap.add_argument("--region", help="Region for --realm (default US)")
    ap.add_argument("--once", action="store_true", help="Process once and exit")
    args = ap.parse_args()

    cfg = load_config()
    changed = False
    for key, val in (("db_url", args.db), ("api_url", args.api_url), ("api_key", args.api_key),
                     ("realm", args.realm), ("region", args.region)):
        if val:
            cfg[key], changed = val, True

    sv_path = args.sv_file or (Path(cfg["sv_file"]) if cfg.get("sv_file") else None)
    if not sv_path or not sv_path.exists():
        _log("Looking for WoW installation...")
        sv_path = find_sv_file()
        if not sv_path:
            _log("Could not find AHOracle.lua. Pass --sv-file or run watcher_gui.py.")
            return 1
        _log(f"Found {sv_path}")
        cfg["sv_file"], changed = str(sv_path), True
    if changed:
        save_config(cfg)

    if args.once:
        run_once(sv_path, cfg)
    else:
        watch(sv_path, cfg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
