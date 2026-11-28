"""aux-addon (https://github.com/shirsig/aux-addon and Classic forks).

    aux.faction["<Realm>|<Faction>"].history["<itemID>:<suffixID>"] =
        "<next_push>#<daily_min_buyout>#<value>@<time>;<value>@<time>;..."

From aux's core/history.lua: while the AH is browsed, `daily_min_buyout` is
the lowest unit buyout seen today; at the next local midnight (`next_push`) it
is pushed onto the data point list with time = that midnight. So every price
belongs to the local day *ending* at its timestamp. aux keeps up to 11 days.

Random-suffix items (suffixID != 0, e.g. "of the Eagle") are skipped: they are
different items that share an item ID.
"""
from __future__ import annotations

from typing import Iterator

from .base import DAY, Context, Source, price_record, realm_dict, split_realm_faction

# Midnight local time ends the observed day. Stepping back 12h lands inside
# that day for any timezone from UTC-12 to UTC+12.
_HALF_DAY = DAY // 2


def _day_ending_at(ts: int) -> int:
    return ts - _HALF_DAY


def parse_history_entry(text: str) -> list[tuple[int, int]]:
    """'1793685600#300#395@1792558800;40414@1792040400' -> [(ts, price), ...]"""
    parts = str(text).split("#")
    out = []
    if len(parts) >= 2 and parts[0] and parts[1]:
        out.append((int(parts[0]), int(float(parts[1]))))   # today's running minimum
    if len(parts) >= 3 and parts[2]:
        for point in parts[2].split(";"):
            value, _, ts = point.partition("@")
            if value and ts:
                out.append((int(ts), int(float(value))))
    return out


class AuxSource(Source):
    name = "aux"
    label = "aux-addon"
    files = ("aux-addon.lua",)
    variables = ("aux",)

    def parse(self, tables: dict, ctx: Context) -> Iterator[dict]:
        factions = (tables.get("aux") or {}).get("faction") or {}
        for key, data in factions.items():
            rf = split_realm_faction(str(key), sep="|")
            if not rf or not isinstance(data, dict):
                continue
            realm, faction = rf
            observations = []
            for item_key, entry in (data.get("history") or {}).items():
                item_id, _, suffix = str(item_key).partition(":")
                if not item_id.isdigit() or suffix not in ("", "0"):
                    continue
                try:
                    points = parse_history_entry(entry)
                except ValueError:
                    continue
                for ts, price in points:
                    observations.append({"item_id": int(item_id), "day": _day_ending_at(ts),
                                         "min_buyout": price})
            rec = price_record(self.name, realm_dict(realm, ctx), faction, observations)
            if rec:
                yield rec
