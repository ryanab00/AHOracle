"""This project's own addon (Addon/AHOracle).

    AHOracleDB = {
        version = 2,
        scans     = { ["<Realm>|<Faction>"] = { scan_timestamp, faction, realm, region,
                        interface, season, hardcore, addon_version, zone,
                        listings = { {item_id, item_name, seller, stack_size,
                                      unit_buyout_price, time_left}, ... } } },
        fragments = { ["<Realm>|<Faction>"] = { listings = { {item_id, stack_size,
                        unit_buyout_price, observed_at}, ... } } },
    }

Full scans become FullScan records. Fragments (listings captured while the
player browses) become PricePoints. Version 1 files keyed both by faction only,
with no realm; those need Context.realm.
"""
from __future__ import annotations

from typing import Iterator

from .base import FACTIONS, Context, Source, clean_listing, price_record, realm_dict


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
            yield {
                "kind": "scan",
                "realm": realm_dict(realm, ctx, scan.get("region")),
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
