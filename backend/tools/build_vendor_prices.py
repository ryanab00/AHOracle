"""Build ahoracle/data/vendor_prices.json from an AuctionDB (AHDB) SavedVariables file.

    python tools/build_vendor_prices.py "path/to/SavedVariables/AuctionDB.lua"

AHDB records each item's GetItemInfo() vendor *sell* price as the first field of
its item DB entry. Vendors in Classic sell trade goods at 4x their sell price, so
for the reagents below (which are bought from vendors, not crafted or farmed)
buy = 4 x sell. Only the whitelisted IDs are written, each checked against the
item name in the file.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ahoracle.sources.luasv import read_variables  # noqa: E402

OUT = ROOT / "ahoracle" / "data" / "vendor_prices.json"
BUY_MULTIPLIER = 4

# Reagents sold by vendors: id -> expected name.
VENDOR_REAGENTS = {
    3371: "Empty Vial", 3372: "Leaded Vial", 8925: "Crystal Vial", 18256: "Imbued Vial",
    2320: "Coarse Thread", 2321: "Fine Thread", 4291: "Silken Thread", 8343: "Heavy Silken Thread",
    14341: "Rune Thread", 2324: "Bleach", 2604: "Red Dye", 2605: "Green Dye", 6260: "Blue Dye",
    4340: "Gray Dye", 4341: "Yellow Dye", 4342: "Purple Dye", 2325: "Black Dye", 10290: "Pink Dye",
    2880: "Weak Flux", 3466: "Strong Flux", 18567: "Elemental Flux", 3857: "Coal",
    2678: "Mild Spices", 2692: "Hot Spices", 3713: "Soothing Spices", 159: "Refreshing Spring Water",
    1179: "Ice Cold Milk", 4289: "Salt", 4399: "Wooden Stock", 4400: "Heavy Stock",
    4470: "Simple Wood", 4471: "Flint and Tinder", 6217: "Copper Rod", 10647: "Engineer's Ink",
    10648: "Blank Parchment", 11291: "Star Wood", 17020: "Arcane Powder", 17194: "Holiday Spices",
}

ENTRY = re.compile(r"^(\d+),.*?\|h\[(.*?)\]\|h")


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 1
    db = read_variables(sys.argv[1], {"AuctionDBSaved"})["AuctionDBSaved"].get("itemDB_2") or {}
    out, problems = {}, []
    for key, val in db.items():
        m = re.match(r"i(\d+)$", str(key))
        if not m or not isinstance(val, str):
            continue
        item_id = int(m.group(1))
        if item_id not in VENDOR_REAGENTS:
            continue
        e = ENTRY.match(val)
        if not e:
            continue
        sell, name = int(e.group(1)), e.group(2)
        if name != VENDOR_REAGENTS[item_id]:
            problems.append(f"{item_id}: expected {VENDOR_REAGENTS[item_id]!r}, file says {name!r}")
            continue
        out[item_id] = {"name": name, "sell": sell, "buy": sell * BUY_MULTIPLIER}
    missing = sorted(set(VENDOR_REAGENTS) - set(out) - {int(p.split(':')[0]) for p in problems})
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(dict(sorted(out.items())), indent=1), encoding="utf-8")
    print(f"wrote {len(out)} vendor prices to {OUT}")
    for p in problems:
        print("  name mismatch:", p)
    if missing:
        print("  not in this file:", ", ".join(VENDOR_REAGENTS[i] for i in missing))
    return 0


if __name__ == "__main__":
    sys.exit(main())
