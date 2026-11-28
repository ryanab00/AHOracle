"""The contract every addon parser implements.

A Source turns one addon's SavedVariables into records of two kinds:

FullScan  — every listing on one realm+faction AH at one moment. Feeds the
            order book, vanished-listing detection and daily bars.
    {"kind": "scan", "realm": {"region", "name"}, "faction", "scan_timestamp",
     "zone", "client": {...}, "listings": [{"item_id", "item_name", "seller",
     "stack_size", "unit_buyout_price", "time_left"}]}

PricePoints — "the cheapest unit buyout seen for item X on day D", which is
            what most AH addons keep. Feeds daily bars only, and never
            overrides a day that has full-scan data.
    {"kind": "prices", "source": "<name>", "realm": {"region", "name"},
     "faction", "observations": [{"item_id", "day", "min_buyout", "quantity"}]}

`day` is the epoch second of 00:00 UTC for the calendar day the price was
seen; `quantity` (optional) is the most units seen that day.

To add an addon: subclass Source, set `name`, `files` and `variables`,
implement `parse`, and register it in sources/__init__.py. See docs/SOURCES.md.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Iterator

DAY = 86400
FACTIONS = ("Alliance", "Horde", "Neutral")


@dataclass
class Context:
    """What the caller knows that SavedVariables files often don't."""
    region: str | None = None        # most addons don't record the region
    realm: str | None = None         # for files that don't record the realm at all


class Source:
    name: str = ""                   # stable id, stored with price points
    label: str = ""                  # human-readable addon name
    files: tuple[str, ...] = ()      # SavedVariables file names this addon writes
    variables: tuple[str, ...] = ()  # top-level Lua variables to read

    def parse(self, tables: dict, ctx: Context) -> Iterator[dict]:
        raise NotImplementedError


# ─── Helpers for implementations ─────────────────────────────────────────

def utc_day(ts: int | float) -> int:
    return int(ts) // DAY * DAY


def split_realm_faction(key: str, sep: str | None = None) -> tuple[str, str] | None:
    """'Doomhowl|Horde' or 'Defias Pillager Alliance' -> (realm, faction)."""
    realm, _, faction = key.rpartition(sep) if sep else key.rpartition(" ")
    if not realm or faction not in FACTIONS:
        return None
    return realm.strip(), faction


def realm_dict(name: str, ctx: Context, region: str | None = None) -> dict:
    return {"region": region or ctx.region or "??", "name": name}


def clean_listing(l: dict) -> dict | None:
    """Normalize one listing; None if it can't be valid (same bounds as the API)."""
    try:
        item_id = int(l["item_id"])
        stack = int(l["stack_size"])
        price = int(l["unit_buyout_price"])
    except (KeyError, TypeError, ValueError):
        return None
    # A price of 0 happens when a buyout is smaller than the stack count.
    if not (0 < item_id <= 10_000_000 and 0 < stack <= 1000 and 0 < price <= 100_000_000_000):
        return None
    try:
        time_left = int(l.get("time_left") or 0)
    except (TypeError, ValueError):
        time_left = 0
    return {
        "item_id": item_id,
        "item_name": (l.get("item_name") or "")[:100],
        "seller": (l.get("seller") or "Unknown")[:50],
        "stack_size": stack,
        "unit_buyout_price": price,
        "time_left": time_left if 0 <= time_left <= 4 else 0,
    }


def price_record(source: str, realm: dict, faction: str, observations: Iterable[dict]) -> dict | None:
    """Collapse observations to one (lowest) price per item per day."""
    best: dict[tuple[int, int], dict] = {}
    for o in observations:
        try:
            item_id, day, price = int(o["item_id"]), utc_day(o["day"]), int(o["min_buyout"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (0 < item_id <= 10_000_000 and 0 < price <= 100_000_000_000):
            continue
        qty = o.get("quantity")
        cur = best.get((item_id, day))
        if cur is None:
            best[(item_id, day)] = {"item_id": item_id, "day": day, "min_buyout": price,
                                    "quantity": int(qty) if qty else None}
        else:
            cur["min_buyout"] = min(cur["min_buyout"], price)
            if qty:
                cur["quantity"] = max(cur["quantity"] or 0, int(qty))
    if not best:
        return None
    return {"kind": "prices", "source": source, "realm": realm, "faction": faction,
            "observations": list(best.values())}
