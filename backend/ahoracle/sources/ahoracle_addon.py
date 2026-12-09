"""This project's own addon (Addon/AHOracle).

    AHOracleDB = {
        version = 2,
        scans     = { ["<Realm>|<Faction>"] = { scan_timestamp, faction, realm, region,
                        interface, season, hardcore, addon_version, zone,
                        listings = { {item_id, item_name, seller, stack_size,
                                      unit_buyout_price, time_left}, ... } } },
        fragments = { ["<Realm>|<Faction>"] = { listings = { {item_id, stack_size,
                        unit_buyout_price, observed_at}, ... } } },
        recipes   = { ["<interface>|<season>"] = { interface, season, hardcore,
                        list = { ["<profession>:<name>"] = { name, profession, spell_id,
                        output_item_id, made_min, made_max, reagents = {{id, count}, ...},
                        seen_at } } } },
    }

Scans also carry `connected`, the realms sharing that AH (connected realms).
Recipes (read from profession windows) become Recipes records.

Full scans become FullScan records. Fragments (listings captured while the
player browses) become PricePoints. Version 1 files keyed both by faction only,
with no realm; those need Context.realm.
"""
from __future__ import annotations

from typing import Iterator

from .base import FACTIONS, Context, Source, clean_listing, price_record, realm_dict


def clean_recipe(r) -> dict | None:
    """Normalize one captured recipe; None if it can't be used."""
    if not isinstance(r, dict) or not r.get("name") or not r.get("profession"):
        return None
    reagents = {}
    for pair in r.get("reagents") or []:
        try:
            item_id, count = int(pair[0]), int(pair[1])
        except (TypeError, ValueError, KeyError, IndexError):
            return None
        if not (0 < item_id <= 10_000_000 and 0 < count <= 1000):
            return None
        reagents[item_id] = reagents.get(item_id, 0) + count
    if not reagents:
        return None

    def num(k, lo, hi):
        try:
            v = int(r.get(k))
        except (TypeError, ValueError):
            return None
        return v if lo <= v <= hi else None

    return {
        "name": str(r["name"])[:120], "profession": str(r["profession"])[:40],
        "spell_id": num("spell_id", 1, 10_000_000),
        "output_item_id": num("output_item_id", 1, 10_000_000),
        "made_min": num("made_min", 1, 1000) or 1,
        "made_max": num("made_max", 1, 1000) or num("made_min", 1, 1000) or 1,
        "reagents": reagents, "seen_at": num("seen_at", 0, 10**10) or 0,
    }


QUALITIES = ("Poor", "Common", "Uncommon", "Rare", "Epic", "Legendary", "Artifact")


def clean_items(items) -> list[dict]:
    """The scan's per-item info table -> [{item_id, quality, required_level, ...}]."""
    out = []
    for k, v in (items.items() if isinstance(items, dict) else enumerate(items or [], 1)):
        if not isinstance(v, dict):
            continue
        try:
            item_id = int(k)
        except (TypeError, ValueError):
            continue
        q, lvl = v.get("q"), v.get("lvl")
        out.append({
            "item_id": item_id,
            "quality": QUALITIES[q] if isinstance(q, int) and 0 <= q < len(QUALITIES) else None,
            "required_level": lvl if isinstance(lvl, int) and 0 <= lvl <= 100 else None,
            "item_class": str(v["cls"])[:40] if v.get("cls") else None,
            "item_subclass": str(v["sub"])[:40] if v.get("sub") else None,
            "equip_slot": str(v["slot"])[:32] if v.get("slot") else None,
        })
    return [i for i in out if 0 < i["item_id"] <= 10_000_000]


def _realm_for(key: str, scan: dict, ctx: Context) -> tuple[str | None, str | None]:
    """(realm, faction) from a v2 "Realm|Faction" key or a v1 "Faction" key."""
    realm, sep, faction = str(key).rpartition("|")
    if not sep:
        faction, realm = str(key), None
    faction = scan.get("faction") or faction
    realm = scan.get("realm") or realm or ctx.realm
    return (realm, faction) if faction in FACTIONS else (None, None)


class AHOracleSource(Source):
    name = "ahoracle"
    label = "AHOracle"
    files = ("AHOracle.lua",)
    variables = ("AHOracleDB",)

    def parse(self, tables: dict, ctx: Context) -> Iterator[dict]:
        db = tables.get("AHOracleDB") or {}

        for key, scan in (db.get("scans") or {}).items():
            if not isinstance(scan, dict):
                continue
            realm, faction = _realm_for(key, scan, ctx)
            ts = int(scan.get("scan_timestamp") or 0)
            if not realm or ts <= 0:
                continue
            realm_info = realm_dict(realm, ctx, scan.get("region"))
            connected = [n for n in scan.get("connected") or [] if isinstance(n, str)][:50]
            if connected:
                realm_info["connected"] = connected
            yield {
                "kind": "scan",
                "realm": realm_info,
                "client": {
                    "interface": scan.get("interface"),
                    "season": scan.get("season"),
                    "hardcore": bool(scan.get("hardcore")),
                    "addon_version": scan.get("addon_version"),
                },
                "faction": faction,
                "scan_timestamp": ts,
                "zone": scan.get("zone") or None,
                # v1 files stored a wrongly mapped duration_hours, never time_left.
                "listings": [c for c in map(clean_listing, scan.get("listings") or []) if c],
                "items": clean_items(scan.get("items")),
            }

        for key, bucket in (db.get("fragments") or {}).items():
            if not isinstance(bucket, dict):
                continue
            realm, faction = _realm_for(key, bucket, ctx)
            if not realm:
                continue
            rec = price_record(
                "ahoracle-fragment", realm_dict(realm, ctx, bucket.get("region")), faction,
                ({"item_id": l.get("item_id"), "day": l.get("observed_at") or 0,
                  "min_buyout": l.get("unit_buyout_price")}
                 for l in bucket.get("listings") or [] if isinstance(l, dict) and l.get("observed_at")),
            )
            if rec:
                yield rec

        for bucket in (db.get("recipes") or {}).values():
            if not isinstance(bucket, dict):
                continue
            recipes = [c for c in map(clean_recipe, (bucket.get("list") or {}).values()) if c]
            if recipes:
                yield {
                    "kind": "recipes",
                    "client": {"interface": bucket.get("interface"), "season": bucket.get("season"),
                               "hardcore": bool(bucket.get("hardcore"))},
                    "recipes": recipes,
                }
