
"""Configuration and WoW install detection for AHOracle Watcher.

Config is stored at ~/.ahoracle/config.json (or %USERPROFILE%\\.ahoracle
on Windows).  Handles first-run WoW auto-detection by checking:
  1. Common install paths on every drive letter (Windows)
  2. Blizzard's registry keys (Windows)
  3. Home-relative paths (macOS / Linux / Wine)
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


APP_DIR     = Path.home() / ".ahoracle"
CONFIG_FILE = APP_DIR / "config.json"

SV_FILENAME = "AHOracle.lua"

DEFAULTS = {
    "sv_file":        None,
    "db_url":         None,   # None = ahoracle.db.default_db_url() (local SQLite)
    "api_url":        None,   # set with api_key to upload instead of writing locally
    "api_key":        None,
    "region":         None,   # default realm for files from addon < 1.4
    "realm":          None,
    "poll_seconds":   2,
    "stable_seconds": 3,
}


# ─── Config I/O ──────────────────────────────────────────────────────────

def load() -> dict:
    cfg = dict(DEFAULTS)
    if CONFIG_FILE.exists():
        try:
            cfg.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
        except Exception:
            pass
    return cfg


def save(cfg: dict) -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


# ─── WoW install detection ───────────────────────────────────────────────

WOW_INSTALL_HINTS = [
    # Windows, most common first
    r"C:\Program Files (x86)\World of Warcraft",
    r"C:\Program Files\World of Warcraft",
    r"C:\World of Warcraft",
    r"C:\Games\World of Warcraft",
    r"C:\Battle.net\World of Warcraft",
    r"D:\World of Warcraft",
    r"D:\Games\World of Warcraft",
    r"E:\World of Warcraft",
    r"E:\Games\World of Warcraft",
    # macOS
    "/Applications/World of Warcraft",
    # Linux / Wine
    "~/.wine/drive_c/Program Files (x86)/World of Warcraft",
    "~/.wine/drive_c/Program Files/World of Warcraft",
    "~/Games/World of Warcraft",
]

CLIENT_FOLDERS = ["_classic_era_", "_anniversary_", "_forever_", "_classic_", "_classic_ptr_"]


def _sv_dirs_under(base: Path) -> list[Path]:
    """SavedVariables folders for every account of every Classic client under a WoW install."""
    found: list[Path] = []
    for root in {base, base.parent}:  # the registry may point at a client subfolder
        for client in CLIENT_FOLDERS:
            acct_root = root / client / "WTF" / "Account"
            try:
                for account in acct_root.iterdir():
                    sv = account / "SavedVariables"
                    if sv.is_dir():
                        found.append(sv)
            except (PermissionError, OSError):
                continue
    return found


def _install_roots() -> list[Path]:
    roots = [Path(os.path.expanduser(h)) for h in WOW_INSTALL_HINTS]
    if sys.platform == "win32":
        try:
            import winreg
            for path in (r"SOFTWARE\WOW6432Node\Blizzard Entertainment\World of Warcraft",
                         r"SOFTWARE\Blizzard Entertainment\World of Warcraft"):
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
                        value, _ = winreg.QueryValueEx(key, "InstallPath")
                        if value:
                            roots.append(Path(value))
                except OSError:
                    continue
        except ImportError:
            pass
    return [r for r in roots if r.exists()]


def find_sv_dirs() -> list[Path]:
    """Every Classic SavedVariables folder on this machine."""
    unique: dict[str, Path] = {}
    for root in _install_roots():
        for d in _sv_dirs_under(root):
            unique.setdefault(str(d.resolve()).lower(), d)
    return sorted(unique.values())


def find_addon_files(sv_dirs: list[Path] | None = None) -> list[Path]:
    """Every SavedVariables file any supported AH addon wrote (see ahoracle.sources)."""
    from .sources import supported_files
    files: list[Path] = []
    for d in sv_dirs if sv_dirs is not None else find_sv_dirs():
        files.extend(supported_files(Path(d)))
    return files


def find_sv_file() -> Path | None:
    """The most recently modified AHOracle.lua, or None."""
    found = [d / SV_FILENAME for d in find_sv_dirs() if (d / SV_FILENAME).exists()]
    return max(found, key=lambda p: p.stat().st_mtime) if found else None


def is_valid_sv_file(path) -> bool:
    p = Path(path)
    return p.is_file() and p.name == SV_FILENAME