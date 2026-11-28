"""Auctionator (https://github.com/Auctionator/Auctionator).

    AUCTIONATOR_PRICE_DATABASE = {
        ["__dbversion"] = <n>,
        ["<Realm> <Faction>"] = <CBOR string>  or  { ...same data as a table... },
    }

Each realm's data (CBOR-encoded via C_EncodingUtil/LibCBOR for every realm
except possibly the one last played) maps a DB key to

    { m = <latest min buyout>,
      l = { ["<day>"] = lowest min buyout that day },
      h = { ["<day>"] = highest min buyout that day },
      a = { ["<day>"] = most units available that day } }

`<day>` counts days since 2020-01-01 (Auctionator.Constants.SCAN_DAY_0).
DB keys are a bare item ID for ordinary items; "gr:" (random suffix), "g:"
(gear by item level) and "p:" (battle pets) keys are skipped.
"""
from __future__ import annotations

from typing import Iterator

import cbor2

from .base import DAY, Context, Source, price_record, realm_dict, split_realm_faction

# 2020-01-01 00:00 UTC. Auctionator uses local midnight, but day N is the same
# calendar date either way, which is what we store.
SCAN_DAY_0_UTC = 1577836800


def _text(v):
    """WoW's CBOR encoder writes Lua strings as CBOR byte strings."""
    return v.decode("utf-8", "replace") if isinstance(v, bytes) else v


def _normalize(obj):
    if isinstance(obj, dict):
        return {_text(k): _normalize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_normalize(v) for v in obj]
    return _text(obj)


def decode_realm_data(value) -> dict:
    """A realm entry is either still a Lua table or a CBOR-encoded string."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            data = cbor2.loads(value.encode("utf-8", "surrogateescape"))
        except Exception:
            return {}
        return _normalize(data) if isinstance(data, dict) else {}
    return {}


def _int_keyed(d) -> dict[int, int]:
    """Lua tables may come back as dicts with str/int keys or as lists."""
    if isinstance(d, list):
        return {i + 1: v for i, v in enumerate(d) if v is not None}
    if not isinstance(d, dict):
        return {}
    out = {}
    for k, v in d.items():
        try:
            out[int(k)] = int(v)
        except (TypeError, ValueError):
            continue
    return out


def daily_lows(rec: dict) -> dict[int, int]:
    """Lowest price per day. Auctionator only stores l[day] when it differs
    from h[day] (the day's highest low), so fall back to h."""
    highs, lows = _int_keyed(rec.get("h")), _int_keyed(rec.get("l"))
    return {day: lows.get(day, high) for day, high in highs.items()} | lows


class AuctionatorSource(Source):
    name = "auctionator"
    label = "Auctionator"
    files = ("Auctionator.lua",)
    variables = ("AUCTIONATOR_PRICE_DATABASE",)

    def parse(self, tables: dict, ctx: Context) -> Iterator[dict]:
        db = tables.get("AUCTIONATOR_PRICE_DATABASE") or {}
        for key, value in db.items():
            if key == "__dbversion":
                continue
            rf = split_realm_faction(str(key))
            if not rf:
                continue
            realm, faction = rf
            observations = []
            for db_key, rec in decode_realm_data(value).items():
                db_key = str(db_key)
                if not db_key.isdigit() or not isinstance(rec, dict):
                    continue
                avail = _int_keyed(rec.get("a"))
                for day, price in daily_lows(rec).items():
                    observations.append({
                        "item_id": int(db_key),
                        "day": SCAN_DAY_0_UTC + day * DAY,
                        "min_buyout": price,
                        "quantity": avail.get(day),
                    })
            rec = price_record(self.name, realm_dict(realm, ctx), faction, observations)
            if rec:
                yield rec
