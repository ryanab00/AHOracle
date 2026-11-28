"""AuctionDB / AHDB (https://github.com/mooreatv/AuctionDB).

    AuctionDBSaved = {
        itemDB_2 = { ["i9830?153"] = "<full item link>", ... },
        ah = { { realm = "...", faction = "...", ts = <epoch>,
                 data = "i<id>[?<suffix>]!<seller>/<auction>&<auction>!<seller>/...i<id>!..." } },
    }
    auction = "<timeLeft>,<count>,<minBid>,<buyout>[,<curBid>]"

AHDB records every listing (a full scan) but not the region.
"""
from __future__ import annotations

import re
from typing import Iterator

from .base import Context, Source, clean_listing, realm_dict

_ITEM_BLOCK = re.compile(r"(i\d+(?:\?\d+)?)!(.*?)(?=(?:i\d+(?:\?\d+)?!)|$)", re.S)
_ITEM_ID = re.compile(r"item:(\d+)")
_ITEM_NAME = re.compile(r"\[(.*?)\]")


def _item_index(item_db: dict) -> dict[str, tuple[int, str]]:
    items = {}
    for key, val in (item_db or {}).items():
        if not isinstance(val, str):
            continue  # _count_ and similar bookkeeping entries
        m = _ITEM_ID.search(val)
        if m:
            name = _ITEM_NAME.search(val)
            items[key] = (int(m.group(1)), name.group(1) if name else "")
    return items


def _listings(data: str, items: dict) -> Iterator[dict]:
    for m in _ITEM_BLOCK.finditer(data or ""):
        item = items.get(m.group(1))
        if not item:
            continue
        item_id, item_name = item
        for seller_block in m.group(2).strip().split("!"):
            seller, sep, auctions = seller_block.partition("/")
            if not sep:
                continue
            for auction in auctions.split("&"):
                f = auction.split(",")
                if len(f) < 4:
                    continue
                try:
                    time_left, count, buyout = int(f[0] or 0), int(f[1] or 0), int(f[3] or 0)
                except ValueError:
                    continue
                if count <= 0 or buyout <= 0:
                    continue
                yield {
                    "item_id": item_id, "item_name": item_name,
                    "seller": seller.strip() or None, "stack_size": count,
                    "unit_buyout_price": buyout // count,
                    "time_left": time_left if 1 <= time_left <= 4 else 0,
                }


class AHDBSource(Source):
    name = "ahdb"
    label = "AuctionDB (AHDB)"
    files = ("AuctionDB.lua",)
    variables = ("AuctionDBSaved",)

    def parse(self, tables: dict, ctx: Context) -> Iterator[dict]:
        db = tables.get("AuctionDBSaved") or {}
        items = _item_index(db.get("itemDB_2"))
        scans = db.get("ah") or []
        if isinstance(scans, dict):
            scans = list(scans.values())
        for entry in scans:
            if not isinstance(entry, dict):
                continue
            realm = entry.get("realm") or ctx.realm
            if not realm:
                continue
            yield {
                "kind": "scan",
                "realm": realm_dict(realm, ctx),
                "client": {},
                "faction": entry.get("faction"),
                "scan_timestamp": int(entry.get("ts") or 0),
                "zone": None,
                "listings": [c for c in map(clean_listing, _listings(entry.get("data"), items)) if c],
            }
