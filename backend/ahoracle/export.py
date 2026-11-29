"""Per-realm price tables for the in-game addon (tooltips, scan suggestions).

The same structure is served by GET /v1/realms/{region}/{slug}/export and
written by the watcher into the addon's AHOracle_Data.lua.

    {
      "region": "US", "realm": "Doomhowl", "flavor": "anniversary",
      "generated_at": 1795900000,
      "factions": {
        "Horde": {
          "last_scan": 1795484833,      # last full scan (0 = never)
          "last_data": 1795392000,      # newest day with any data
          "items": { 13463: [market, min_buyout, avg7, sold14, day], ... }
        }, ...
      }
    }

Per item (copper per unit; 0 = unknown):
  market     latest day's market value (min buyout on price-point-only days)
  min_buyout latest day's lowest buyout
  avg7       mean daily price over the 7 days ending at the realm's newest data
  sold14     units classified SOLD in the last 14 days
  day        epoch of the latest day with a price
"""
from __future__ import annotations

import time
from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import FACTIONS, DimRealm, ImportLog, MarketDaily, ScanLog

DAY = 86400
WINDOW_DAYS = 14


def realm_export(session: Session, realm: DimRealm, now: int | None = None) -> dict:
    now = now or int(time.time())
    out = {"region": realm.region, "realm": realm.name, "slug": realm.slug,
           "flavor": realm.flavor, "generated_at": now, "factions": {}}

    last_scans = dict(session.execute(
        select(ScanLog.faction, func.max(ScanLog.scan_timestamp))
        .where(ScanLog.realm_id == realm.realm_id).group_by(ScanLog.faction)
    ).all())
    last_imports = dict(session.execute(
        select(ImportLog.faction, func.max(ImportLog.last_day))
        .where(ImportLog.realm_id == realm.realm_id).group_by(ImportLog.faction)
    ).all())

    for faction in FACTIONS:
        newest = session.scalar(
            select(func.max(MarketDaily.day))
            .where(MarketDaily.realm_id == realm.realm_id, MarketDaily.faction == faction)
        )
        if newest is None:
            continue
        rows = session.execute(
            select(MarketDaily.item_id, MarketDaily.day, MarketDaily.market_value,
                   MarketDaily.min_buyout, MarketDaily.sold_units)
            .where(MarketDaily.realm_id == realm.realm_id, MarketDaily.faction == faction,
                   MarketDaily.day > newest - WINDOW_DAYS * DAY)
            .order_by(MarketDaily.item_id, MarketDaily.day)
        ).all()

        by_item: dict[int, list] = defaultdict(list)
        for r in rows:
            by_item[r.item_id].append(r)

        items = {}
        for item_id, days in by_item.items():
            priced = [d for d in days if (d.market_value or d.min_buyout)]
            if not priced:
                continue
            last = priced[-1]
            recent = [(d.market_value or d.min_buyout) for d in priced if d.day > newest - 7 * DAY]
            items[item_id] = [
                int(last.market_value or last.min_buyout or 0),
                int(last.min_buyout or 0),
                int(sum(recent) / len(recent)) if recent else 0,
                int(sum(d.sold_units or 0 for d in days)),
                int(last.day),
            ]

        out["factions"][faction] = {
            "last_scan": int(last_scans.get(faction) or 0),
            "last_data": int(max(newest, last_imports.get(faction) or 0)),
            "items": items,
        }
    return out


# ─── Lua serialization ───────────────────────────────────────────────────

def _lua_str(s: str) -> str:
    out = ['"']
    for ch in s:
        o = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif o < 32 or o == 127:
            out.append(f"\\{o:03d}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _lua(v, indent: int = 0) -> str:
    pad = "  " * indent
    if v is None:
        return "nil"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(int(v)) if float(v).is_integer() else repr(float(v))
    if isinstance(v, str):
        return _lua_str(v)
    if isinstance(v, list):
        # Short numeric rows (item price tuples) stay on one line.
        return "{" + ",".join(_lua(x) for x in v) + "}"
    if isinstance(v, dict):
        lines = ["{"]
        for k, val in v.items():
            key = f"[{k}]" if isinstance(k, int) else f"[{_lua_str(str(k))}]"
            lines.append(f"{pad}  {key}={_lua(val, indent + 1)},")
        lines.append(pad + "}")
        return "\n".join(lines)
    raise TypeError(f"can't serialize {type(v).__name__} to Lua")


def _vendor_prices() -> dict[int, int]:
    from .crafting import vendor_prices
    return dict(sorted(vendor_prices().items()))


def addon_data_lua(exports: list[dict], source: str, now: int | None = None) -> str:
    """The contents of AHOracle_Data.lua: realm exports keyed by realm name."""
    data = {
        "version": 1,
        "generated_at": now or int(time.time()),
        "source": source,
        "realms": {f"{e['region']}-{e['realm']}": e for e in exports},
        # Vendor buy prices of common reagents (copper); the game has no API for them.
        "vendor": _vendor_prices(),
    }
    return ("-- Generated by the AHOracle watcher. Do not edit; it is overwritten.\n"
            "-- Loaded by the AHOracle addon at login / reload.\n"
            f"AHOracleData = {_lua(data)}\n")
