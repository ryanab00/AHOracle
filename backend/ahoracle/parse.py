"""Parse AHOracle or AHDB SavedVariables into Python data structures."""
from pathlib import Path
import re
import slpp
import math

FACTIONS = ("Alliance", "Horde", "Neutral")


def _slpp_parse(text: str):
    # Support both slpp versions
    for name in ("decode", "parse"):
        fn = getattr(slpp, name, None)
        if callable(fn):
            return fn(text)
    cls = getattr(slpp, "SLPP", None)
    if cls is not None:
        parser = cls()
        for name in ("decode", "parse"):
            fn = getattr(parser, name, None)
            if callable(fn):
                return fn(text)
    raise RuntimeError("The installed 'slpp' package has no usable parser.")


def parse_saved_variables(path) -> dict:
    text = Path(path).read_text(encoding="utf-8")
    
    # 1. Locate the table assignment (AHOracleDB or AuctionDBSaved)
    match = re.search(r'(AHOracleDB|AuctionDBSaved)\s*=\s*(\{)', text)
    if not match:
        raise ValueError(f"No known database table found in {path}")
        
    brace = match.start(2)
    return _slpp_parse(text[brace:])


def extract_scans(db: dict, default_realm: dict | None = None):
    """Yield normalized scan dicts (the format pipeline.ingest_scan expects).

    `default_realm` ({"region": "US", "name": "Doomhowl"}) is used for files
    written by addon versions that did not record the realm. Scans with no
    realm and no default are skipped, since they can't be attributed.
    """
    default_realm = default_realm or {}
    raw = extract_ahdb_scans(db) if "ah" in db else extract_ahoracle_scans(db)
    for faction, scan in raw:
        realm = scan.get("realm") or default_realm
        if not realm.get("name"):
            print(f"warning: skipping {faction} scan with no realm "
                  f"(pass --realm/--region for files from addon < 1.4)")
            continue
        # AHDB records the realm name but not the region.
        region = realm.get("region") or default_realm.get("region") or "??"
        scan["realm"] = {"region": region, "name": realm["name"]}
        scan.setdefault("client", {})
        yield faction, scan


# ─── AHDB Parser ─────────────────────────────────────────────────────────

def extract_ahdb_scans(db):
    ah_list = db.get("ah", [])
    item_db = db.get("itemDB_2", {})
    
    # 1. Build a mapping of item_key (e.g. "i9830?153") to item_id and item_name
    items = {}
    for key, val in item_db.items():
        # Skip non-string values like _count_ or _infoCount_
        if not isinstance(val, str):
            continue
            
        # AHDB stores item data in a pipe-delimited string. 
        # We extract the ID and Name directly from the full string.
        id_match = re.search(r'item:(\d+)', val)
        item_id = int(id_match.group(1)) if id_match else 0
        
        name_match = re.search(r'\[(.*?)\]', val)
        name = name_match.group(1) if name_match else "Unknown"
        
        if item_id:
            items[key] = {
                "item_id": item_id,
                "item_name": name,
            }
            
    # 2. Parse the compressed auction data
    for scan_entry in ah_list:
        faction = scan_entry.get("faction", "Unknown")
        ts = int(scan_entry.get("ts", 0))
        data_str = scan_entry.get("data", "")
        
        listings = []
        
        # Regex to find item blocks: matches "i123" or "i123?456" followed by "!"
        pattern = r'(i\d+(?:\?\d+)?)!(.*?)(?=(?:i\d+(?:\?\d+)?!)|$)'
        
        for match in re.finditer(pattern, data_str):
            item_key = match.group(1)
            block = match.group(2).strip()
            
            item_info = items.get(item_key, {})
            item_id = item_info.get("item_id", 0)
            item_name = item_info.get("item_name", "Unknown")
            
            if not item_id:
                continue

            # Block format: "seller1/a1&a2!seller2/a1..."
            seller_blocks = block.split('!')
            for sb in seller_blocks:
                if not sb: continue
                parts = sb.split('/')
                if len(parts) >= 2:
                    seller = parts[0].strip()
                    if not seller:
                        seller = "Unknown"
                    auctions_str = parts[1]
                    auctions = auctions_str.split('&')
                    for auc in auctions:
                        fields = auc.split(',')
                        if len(fields) >= 4:
                            # format: timeleft,itemCount,minBid,buyoutPrice,curBid
                            timeleft = int(fields[0]) if fields[0] else 0
                            itemCount = int(fields[1]) if fields[1] else 0
                            minBid = int(fields[2]) if fields[2] else 0
                            buyoutPrice = int(fields[3]) if fields[3] else 0
                            
                            if itemCount > 0 and buyoutPrice > 0:
                                listings.append({
                                    "item_id": item_id,
                                    "item_name": item_name,
                                    "seller": seller,
                                    "stack_size": itemCount,
                                    "unit_buyout_price": math.floor(buyoutPrice / itemCount),
                                    "time_left": int(timeleft) if 1 <= timeleft <= 4 else 0,
                                })
                                
        yield faction, {
            "faction": faction,
            "scan_timestamp": ts,
            "zone": None,
            "realm": ({"region": None, "name": scan_entry["realm"]}
                      if scan_entry.get("realm") else None),
            "listings": [c for c in (_clean_listing(l) for l in listings) if c],
        }


# ─── AHOracle Parser ─────────────────────────────────────────────────────
#
# Addon >= 1.4 keys scans by "<realm>|<faction>" and stores realm/client info
# on each scan. Older versions keyed by faction only, with no realm.

def _clean_listing(l: dict) -> dict | None:
    try:
        item_id = int(l["item_id"])
        stack = int(l["stack_size"])
        price = int(l["unit_buyout_price"])
    except (KeyError, TypeError, ValueError):
        return None
    # Same bounds the ingest API enforces. A price of 0 happens when a
    # buyout is smaller than the stack count (under 1 copper per unit).
    if not (0 < item_id <= 10_000_000 and 0 < stack <= 1000 and 0 < price <= 100_000_000_000):
        return None
    try:
        time_left = int(l.get("time_left") or 0)
    except (TypeError, ValueError):
        time_left = 0
    if not 0 <= time_left <= 4:
        time_left = 0
    # Pre-1.4 addons stored a wrongly mapped duration_hours instead; it is ignored.
    return {
        "item_id": item_id,
        "item_name": (l.get("item_name") or "")[:100],
        "seller": (l.get("seller") or "Unknown")[:50],
        "stack_size": stack,
        "unit_buyout_price": price,
        "time_left": time_left,
    }


def extract_ahoracle_scans(db: dict):
    scans = db.get("scans") or {}
    for key, scan in scans.items():
        if not isinstance(scan, dict):
            continue
        faction = scan.get("faction") or (key if key in FACTIONS else None)
        if faction not in FACTIONS:
            continue
        ts = int(scan.get("scan_timestamp") or 0)
        if ts <= 0:
            continue

        realm = None
        if scan.get("realm"):
            realm = {"region": scan.get("region"), "name": scan["realm"]}

        listings = [c for c in (_clean_listing(l) for l in scan.get("listings") or []) if c]
        yield faction, {
            "faction": faction,
            "scan_timestamp": ts,
            "zone": scan.get("zone") or None,
            "realm": realm,
            "client": {
                "interface": scan.get("interface"),
                "season": scan.get("season"),
                "hardcore": bool(scan.get("hardcore")),
                "addon_version": scan.get("addon_version"),
            },
            "listings": listings,
        }
