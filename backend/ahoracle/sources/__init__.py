"""Parsers for auction house addons' SavedVariables.

Usage:
    from ahoracle.sources import read_file, Context
    records = read_file(path, Context(region="US"))

Supported addons are listed in SOURCES. Adding one is a single file; see
docs/SOURCES.md.
"""
from __future__ import annotations

from pathlib import Path

from .ahdb import AHDBSource
from .ahoracle_addon import AHOracleSource
from .auctionator import AuctionatorSource
from .aux_addon import AuxSource
from .base import Context, Source
from .luasv import read_variables

SOURCES: list[Source] = [AHOracleSource(), AHDBSource(), AuxSource(), AuctionatorSource()]

_BY_FILE = {f.lower(): s for s in SOURCES for f in s.files}


def source_for(path: Path | str) -> Source | None:
    return _BY_FILE.get(Path(path).name.lower())


def supported_files(sv_dir: Path) -> list[Path]:
    """Every SavedVariables file in `sv_dir` that some source can read."""
    if not sv_dir.is_dir():
        return []
    return sorted(p for p in sv_dir.iterdir() if p.is_file() and p.name.lower() in _BY_FILE)


def read_file(path: Path | str, ctx: Context | None = None) -> list[dict]:
    """Parse one SavedVariables file into FullScan / PricePoints records."""
    source = source_for(path)
    if source is None:
        raise ValueError(f"No parser for {Path(path).name}")
    tables = read_variables(path, set(source.variables))
    return list(source.parse(tables, ctx or Context()))


__all__ = ["SOURCES", "Context", "Source", "read_file", "source_for", "supported_files"]
